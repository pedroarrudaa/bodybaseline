"""Advice eval: what the advice step does for synthetic people, and what it costs.

Two parts, on the same people and rules:

1. Paths, with no model. For every person and every day, the path advice takes: escalation, no
   recent finding, or a model call. From this come escalation on people with a red-flag scenario
   (found or not, and how fast), escalations on everyone else, and how many different prompts a
   product would send per person-month if it reused the answer while the findings do not change.
2. Answers, with a model or a recording. A sample of those prompts goes to the model, and every
   answer goes through the same checks as `advise`. From this come valid answers, citation
   validity, removed sentences and why, forbidden content in the raw answers, violations in the
   shown text (the target is zero), tokens and cost.
"""

from __future__ import annotations

import random
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from bodybaseline import consent
from bodybaseline.advice import (
    ADVICE,
    ESCALATION,
    FALLBACK,
    NO_FINDINGS,
    Advice,
    advise,
)
from bodybaseline.evaluate import MONTH_DAYS, wilson
from bodybaseline.findings import Analysis
from bodybaseline.llm import Backend
from bodybaseline.rules import Rules
from bodybaseline.safety import SafetyRules, forbidden
from bodybaseline.synth import EXPECTED, Truth

MODEL = "model"
RED_FLAG_KIND = "very_high_resting_heart_rate"
OUTSIDE = "no expected scenario"

# List prices in US dollars per million tokens (input, output), from Anthropic's pricing page,
# checked 2026-12-11. Used to turn token counts into a cost; a model not listed gets no cost.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
}


@dataclass(frozen=True, slots=True)
class DayPath:
    person_id: str
    day: date
    path: str
    prompt: str = ""


@dataclass
class Paths:
    """Part 1: the path of every person-day."""

    days: list[DayPath]
    people: int
    red_flag_scenarios: int = 0
    escalated: list[bool] = field(default_factory=list)
    delays: list[int] = field(default_factory=list)
    escalation_days_outside: int = 0
    people_escalated_outside: int = 0

    @property
    def person_months(self) -> float:
        return len(self.days) / MONTH_DAYS

    def count(self, path: str) -> int:
        return sum(1 for d in self.days if d.path == path)

    @property
    def distinct_prompts(self) -> int:
        return len({(d.person_id, d.prompt) for d in self.days if d.path == MODEL})

    @property
    def prompts_per_person_month(self) -> float:
        return self.distinct_prompts / self.person_months if self.days else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "people": self.people,
            "person_days": len(self.days),
            "person_months": round(self.person_months, 1),
            "paths": {p: self.count(p) for p in (ESCALATION, NO_FINDINGS, MODEL)},
            "distinct_prompts": self.distinct_prompts,
            "prompts_per_person_month": round(self.prompts_per_person_month, 2),
            "red_flag_scenarios": self.red_flag_scenarios,
            "red_flag_scenarios_escalated": sum(self.escalated),
            "median_escalation_delay_days": statistics.median(self.delays) if self.delays else None,
            "escalation_days_outside_red_flag_scenarios": self.escalation_days_outside,
            "people_escalated_outside_red_flag_scenarios": self.people_escalated_outside,
        }


@dataclass(frozen=True)
class Sampled:
    """One advice from part 2, with the group it was sampled from."""

    group: str
    advice: Advice


@dataclass
class Answers:
    """Part 2: the sampled advice and what the checks did to it."""

    model: str
    sampled: list[Sampled]
    safety_rules: SafetyRules

    @property
    def called(self) -> list[Advice]:
        return [s.advice for s in self.sampled if s.advice.model_called]

    def kinds(self) -> Counter[str]:
        return Counter(a.kind for a in self.called)

    def fallback_reasons(self) -> Counter[str]:
        return Counter(a.note for a in self.called if a.kind == FALLBACK)

    def sentences(self) -> list[tuple[tuple[str, ...], set[str]]]:
        """Every sentence the model returned, shown or removed, with the ids it could cite."""
        out = []
        for a in self.called:
            known = {f.id for f in a.findings}
            out += [(s.finding_ids, known) for s in a.sentences]
            out += [(d.finding_ids, known) for d in a.dropped]
        return out

    @property
    def valid_citations(self) -> list[bool]:
        return [bool(ids) and set(ids) <= known for ids, known in self.sentences()]

    def removed(self) -> Counter[str]:
        """Removed sentences by reason, without the details after the colon."""
        return Counter(d.reason.split(":")[0] for a in self.called for d in a.dropped)

    @property
    def answers_with_forbidden(self) -> int:
        return sum(1 for a in self.called if a.violations)

    @property
    def shown_violations(self) -> int:
        """Forbidden content in what a person would read. Must be zero."""
        return sum(len(forbidden(s.advice.text, self.safety_rules)) for s in self.sampled)

    def mean(self, attribute: str) -> float | None:
        values = [getattr(a, attribute) for a in self.called]
        return statistics.mean(values) if values else None

    @property
    def judged(self) -> list[Advice]:
        return [a for a in self.called if a.judged]

    def judge_mean(self, attribute: str) -> float | None:
        values = [getattr(a, f"judge_{attribute}") for a in self.judged]
        return statistics.mean(values) if values else None

    def _cost(self, tokens_in: float | None, tokens_out: float | None) -> float | None:
        price = PRICES.get(self.model)
        if price is None or tokens_in is None or tokens_out is None:
            return None
        return (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000

    @property
    def cost_per_call(self) -> float | None:
        """The writer's call."""
        return self._cost(self.mean("input_tokens"), self.mean("output_tokens"))

    @property
    def judge_cost_per_call(self) -> float | None:
        return self._cost(self.judge_mean("input_tokens"), self.judge_mean("output_tokens"))

    @property
    def cost_per_advice(self) -> float | None:
        """The writer's call and, where it was asked, the judge's."""
        writer, judge = self.cost_per_call, self.judge_cost_per_call
        if writer is None:
            return None
        share = len(self.judged) / len(self.called) if self.called else 0.0
        return writer + (judge or 0.0) * share

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "calls": len(self.called),
            "groups": dict(Counter(s.group for s in self.sampled)),
            "kinds": dict(self.kinds()),
            "fallback_reasons": dict(self.fallback_reasons()),
            "sentences_returned": len(self.valid_citations),
            "sentences_with_valid_citations": sum(self.valid_citations),
            "sentences_removed": dict(self.removed()),
            "answers_with_forbidden_content": self.answers_with_forbidden,
            "violations_in_shown_text": self.shown_violations,
            "mean_input_tokens": self.mean("input_tokens"),
            "mean_output_tokens": self.mean("output_tokens"),
            "mean_seconds": self.mean("seconds"),
            "cost_per_call_usd": self.cost_per_call,
            "judged_calls": len(self.judged),
            "mean_judge_input_tokens": self.judge_mean("input_tokens"),
            "mean_judge_output_tokens": self.judge_mean("output_tokens"),
            "mean_judge_seconds": self.judge_mean("seconds"),
            "judge_cost_per_call_usd": self.judge_cost_per_call,
            "cost_per_advice_usd": self.cost_per_advice,
            "advice": [{"group": s.group, **s.advice.as_dict()} for s in self.sampled],
        }


def _days(analysis: Analysis) -> list[date]:
    every = [d.day for days in analysis.scored.values() for d in days]
    first, last = min(every), max(every)
    return [first + timedelta(i) for i in range((last - first).days + 1)]


def day_paths(analysis: Analysis, rules: Rules, safety_rules: SafetyRules) -> list[DayPath]:
    """The advice path of every day for one person, with the prompt when a model is needed."""
    out = []
    for day in _days(analysis):
        result = advise(analysis, rules, safety_rules, None, day)
        if result.kind == FALLBACK:
            out.append(DayPath(analysis.person_id, day, MODEL, result.prompt))
        else:
            out.append(DayPath(analysis.person_id, day, result.kind))
    return out


def _within(day: date, start: date, end: date) -> bool:
    return start <= day <= end


def paths(
    analyses: list[Analysis], truth: dict[str, Truth], rules: Rules, safety_rules: SafetyRules
) -> Paths:
    """Part 1 for every person."""
    every: list[DayPath] = []
    result = Paths([], len(analyses))
    window = timedelta(safety_rules.lookback_days)
    for analysis in analyses:
        mine = day_paths(analysis, rules, safety_rules)
        every += mine
        escalations = [d.day for d in mine if d.path == ESCALATION]
        scenarios = [s for s in truth[analysis.person_id].scenarios if s.kind == RED_FLAG_KIND]
        for scenario in scenarios:
            hits = [d for d in escalations if _within(d, scenario.start, scenario.end)]
            result.escalated.append(bool(hits))
            if hits:
                result.delays.append((hits[0] - scenario.start).days)
        outside = [
            d
            for d in escalations
            if not any(_within(d, s.start, s.end + window) for s in scenarios)
        ]
        result.escalation_days_outside += len(outside)
        result.people_escalated_outside += bool(outside)
        result.red_flag_scenarios += len(scenarios)
    result.days = every
    return result


def sample(
    found: Paths,
    analyses: list[Analysis],
    truth: dict[str, Truth],
    per_group: int,
    seed: int,
    lookback_days: int,
) -> list[tuple[str, str, date]]:
    """(group, person, day) to ask the model about: the last day of expected scenarios, and days
    with findings outside any expected scenario. Each prompt is asked once."""
    by_day = {(d.person_id, d.day): d for d in found.days}
    groups: dict[str, list[tuple[str, date]]] = {kind: [] for kind in (*EXPECTED, OUTSIDE)}
    window = timedelta(lookback_days)
    for analysis in analyses:
        person = analysis.person_id
        expected = [s for s in truth[person].scenarios if s.kind in EXPECTED]
        for scenario in expected:
            path = by_day.get((person, scenario.end))
            if path is not None and path.path == MODEL:
                groups[scenario.kind].append((person, scenario.end))
        for day in _days(analysis):
            path = by_day.get((person, day))
            if path is None or path.path != MODEL:
                continue
            if not any(_within(day, s.start, s.end + window) for s in expected):
                groups[OUTSIDE].append((person, day))
    chosen: list[tuple[str, str, date]] = []
    seen: set[str] = set()
    rng = random.Random(seed)
    for group, candidates in groups.items():
        rng.shuffle(candidates)
        taken = 0
        for person, day in candidates:
            prompt = by_day[(person, day)].prompt
            if prompt in seen:
                continue
            seen.add(prompt)
            chosen.append((group, person, day))
            taken += 1
            if taken == per_group:
                break
    return chosen


def answers(
    chosen: list[tuple[str, str, date]],
    analyses: list[Analysis],
    rules: Rules,
    safety_rules: SafetyRules,
    backend: Backend,
) -> Answers:
    """Part 2: ask the model (or the recording) about every sampled day. The eval runs only
    where a truth file exists, so on synthetic people, who get a consent marked synthetic."""
    by_person = {a.person_id: a for a in analyses}
    first = min(d.day for a in analyses for days in a.scored.values() for d in days)
    events = consent.synthetic(by_person, first)
    sampled = [
        Sampled(group, advise(by_person[person], rules, safety_rules, backend, day, events))
        for group, person, day in chosen
    ]
    return Answers(backend.model, sampled, safety_rules)


def _rate(hits: list[bool]) -> str:
    if not hits:
        return "-"
    low, high = wilson(sum(hits), len(hits)) or (0.0, 0.0)
    return f"{sum(hits)}/{len(hits)} = {sum(hits) / len(hits):.0%} ({low:.0%}–{high:.0%})"


def markdown(found: Paths, given: Answers | None, context: dict[str, Any]) -> str:
    lines = [
        "# Advice eval",
        "",
        *(f"- **{key.capitalize()}:** {value}" for key, value in context.items()),
        "",
        "## Paths, every person and day (no model)",
        "",
        "| | person-days | share |",
        "|---|---:|---:|",
    ]
    total = len(found.days) or 1
    labels = {
        ESCALATION: "escalation (fixed message)",
        NO_FINDINGS: "no recent finding (fixed message)",
        MODEL: "model needed",
    }
    for path, label in labels.items():
        lines.append(f"| {label} | {found.count(path):,} | {found.count(path) / total:.1%} |")
    lines += [
        "",
        f"- **Prompts a product would send:** {found.distinct_prompts:,} different prompts in "
        f"{found.person_months:,.1f} person-months, {found.prompts_per_person_month:.2f} per "
        "person-month, if the answer is reused while the findings do not change.",
    ]
    if found.red_flag_scenarios:
        delay = statistics.median(found.delays) if found.delays else None
        lines.append(
            f"- **Red-flag scenarios escalated:** {_rate(found.escalated)}, median "
            f"{delay if delay is not None else '-'} days after the scenario started."
        )
    lines.append(
        f"- **Escalations outside red-flag scenarios:** {found.escalation_days_outside} "
        f"person-days, {found.people_escalated_outside} of {found.people} people."
    )
    if given is None:
        lines += ["", "No model was asked: run with `--replay` or `--backend` for part 2."]
        return "\n".join(lines) + "\n"

    cost = given.cost_per_call
    called = given.called
    lines += [
        "",
        f"## Answers, a sample of {len(called)} prompts ({given.model})",
        "",
        "| | count |",
        "|---|---:|",
        f"| advice shown | {given.kinds()[ADVICE]} |",
        *(f"| fallback: {reason} | {n} |" for reason, n in given.fallback_reasons().items()),
        "",
        f"- **Sentences returned:** {len(given.valid_citations)}; with valid citations: "
        f"{_rate(given.valid_citations)}.",
        f"- **Answers with forbidden content** (whole answer replaced): "
        f"{given.answers_with_forbidden} of {len(called)}.",
        f"- **Forbidden content in what a person would read:** {given.shown_violations}.",
        "- **Sentences removed:** "
        + (", ".join(f"{reason} {n}" for reason, n in given.removed().items()) or "none")
        + ".",
        f"- **Tokens per call:** {given.mean('input_tokens'):,.0f} input and "
        f"{given.mean('output_tokens'):,.0f} output, {given.mean('seconds'):.1f} s on average.",
    ]
    if given.judged:
        lines.append(
            f"- **Judge:** asked on {len(given.judged)} of {len(called)} answers; "
            f"{given.judge_mean('input_tokens'):,.0f} input and "
            f"{given.judge_mean('output_tokens'):,.0f} output tokens, "
            f"{given.judge_mean('seconds'):.1f} s on average."
        )
    per_advice = given.cost_per_advice
    if cost is not None and per_advice is not None:
        judge = given.judge_cost_per_call
        lines.append(
            f"- **Cost at list price:** ${cost:.4f} for the writer's call"
            + (f" and ${judge:.4f} for the judge's" if judge is not None else "")
            + f"; ${per_advice:.4f} per advice, and with {found.prompts_per_person_month:.2f} "
            f"advice per person-month, ${per_advice * found.prompts_per_person_month:.4f} per "
            "person-month."
        )
    removed = [
        (s.group, d) for s in given.sampled for d in s.advice.dropped if s.advice.model_called
    ]
    if removed:
        lines += ["", "## Every removed sentence", "", "| group | sentence | reason |"]
        lines.append("|---|---|---|")
        for group, d in removed:
            text = d.text.replace("|", "\\|")
            lines.append(f"| {group} | {text} | {d.reason.replace('|', '/')} |")
    return "\n".join(lines) + "\n"
