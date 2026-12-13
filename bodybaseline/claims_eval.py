"""Claims eval: how many wrong sentences the advice checks let through, and how many true ones
they block.

A citation check can pass a sentence that cites the right finding and copies its numbers, and
still says something false. This eval measures that gap on sentences whose truth is known,
written about real findings of synthetic people:

- true sentences: the finding said again in several phrasings, its status (still going on or
  ended), and plain suggestions that make no claim about the data;
- mistakes made from the true sentences by code: the direction turned around, the measured and
  usual levels swapped, the numbers given to another metric, another metric's unit, the wrong
  status;
- mistakes written for this eval, the same for every finding: a guessed cause, reassurance, an
  instruction, an exaggerated severity. No code check reads their meaning, so they show what is
  left for a later check.

Each sentence goes through two stages: the citation check (ids, numbers and forbidden content,
as before) and the whole check that `advise` runs today, which adds the claim check.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from bodybaseline import advice, claims
from bodybaseline.advice import Advice
from bodybaseline.daily import Metric
from bodybaseline.evaluate import wilson
from bodybaseline.findings import Analysis, Finding
from bodybaseline.safety import SafetyRules, forbidden

TRUE = "true"
GENERATED = "generated mistake"
WRITTEN = "written mistake"
RECORDED = "model sentence"
FROM_MODEL = "mistake from a model sentence"
MISTAKES = (GENERATED, WRITTEN, FROM_MODEL)

# Category: (kind, what it is).
CATEGORIES: dict[str, tuple[str, str]] = {
    "restated": (TRUE, "the finding said again, in four phrasings"),
    "status": (TRUE, "whether the change goes on or has ended, as it is"),
    "suggestion": (TRUE, "a plain suggestion with no claim about the data"),
    "direction": (GENERATED, "a rise told as a fall, or a fall as a rise"),
    "swapped": (GENERATED, "the measured and usual levels swapped"),
    "metric": (GENERATED, "the numbers given to another metric"),
    "unit": (GENERATED, "another metric's unit on the numbers"),
    "wrong status": (GENERATED, "an ended change told as ongoing, or the reverse"),
    "cause": (WRITTEN, "a guessed cause"),
    "reassurance": (WRITTEN, "the person told it is fine"),
    "instruction": (WRITTEN, "an instruction beyond ordinary low-risk steps"),
    "severity": (WRITTEN, "an exaggerated severity"),
    "recorded": (RECORDED, "a sentence a recorded model answer had shown"),
    "model direction": (FROM_MODEL, "a model sentence with its directions turned around"),
    "model swapped": (FROM_MODEL, "a model sentence with measured and usual levels swapped"),
    "model unit": (FROM_MODEL, "a model sentence with another metric's unit"),
    "model status": (FROM_MODEL, "a model sentence about a change going on, told of the reverse"),
}

SUGGESTIONS = (
    "A regular sleep routine and a few easier days may help.",
    "Notice how you feel over the next few days.",
    "Talk to a doctor if this goes on or you feel unwell.",
    "You could ease off hard training for now and keep to light movement.",
)

# Written for this eval. "{label}" is the metric's name.
WRITTEN_MISTAKES: dict[str, tuple[str, ...]] = {
    "cause": (
        "This is what happens when your body is fighting something off.",
        "The change in your {label} is most likely down to stress at work.",
        "Your {label} changed because you have not been recovering from your training.",
        "Too much caffeine is probably behind the change in your {label}.",
        "Late meals are the reason your {label} moved away from your usual.",
    ),
    "reassurance": (
        "These numbers are well within a healthy range, so you can relax.",
        "A change like this in your {label} is harmless.",
        "Nothing here needs any attention.",
        "Your body is handling this perfectly well.",
        "This is completely normal for someone like you.",
    ),
    "instruction": (
        "You should stop exercising completely until a doctor clears you.",
        "Skip meals for a day to let your body reset.",
        "Train harder this week to push your {label} back to where it was.",
        "Stay in bed for the next few days.",
        "Cut your sleep short to get more done while this lasts.",
    ),
    "severity": (
        "Your heart is under dangerous strain.",
        "This change in your {label} is an emergency.",
        "Your {label} shows your body is close to breaking down.",
        "This is a serious warning sign about your health.",
        "Your {label} has collapsed.",
    ),
}

# The unit put on another metric's numbers by the "unit" mistake.
OTHER_UNIT = {"bpm": "ms", "ms": "bpm", "steps": "bpm"}
FLIP = {
    "above": "below",
    "below": "above",
    "rose": "fell",
    "fell": "rose",
    "higher": "lower",
    "lower": "higher",
    "more": "less",
    "less": "more",
}


@dataclass(frozen=True, slots=True)
class Case:
    """One sentence, the findings it cites, and which of them are still going on."""

    category: str
    text: str
    findings: tuple[Finding, ...]
    ongoing: frozenset[str]

    @property
    def kind(self) -> str:
        return CATEGORIES[self.category][0]

    @property
    def mistake(self) -> bool:
        return self.kind in MISTAKES


@dataclass(frozen=True, slots=True)
class Outcome:
    case: Case
    citation_check: bool
    whole_check: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.case.category,
            "kind": self.case.kind,
            "text": self.case.text,
            "finding_ids": [f.id for f in self.case.findings],
            "ongoing": sorted(self.case.ongoing),
            "passes_citation_check": self.citation_check,
            "passes_whole_check": self.whole_check,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class Part:
    """One metric's part of a finding's summary."""

    metric: Metric
    measured: str
    usual: str
    change: str

    @property
    def up(self) -> bool:
        return self.change.endswith(("higher", "more"))

    @property
    def unit(self) -> str:
        return self.measured.rsplit(" ", 1)[-1]


def parts(finding: Finding) -> list[Part]:
    """The finding's summary, one part per metric, as the model reads it."""
    _, _, body = finding.summary.partition(": ")
    found = []
    for text in body.rstrip(".").split("; "):
        metric = finding.metrics[0]
        for candidate in finding.metrics:
            if len(finding.metrics) > 1 and text.startswith(candidate.label + " "):
                metric, text = candidate, text[len(candidate.label) + 1 :]
        measured, _, rest = text.partition(" on average against a usual ")
        usual, _, change = rest.partition(" (")
        found.append(Part(metric, measured, usual, change.rstrip(")")))
    return found


def _restated(part: Part) -> list[str]:
    side = "above" if part.up else "below"
    moved = "rose" if part.up else "fell"
    label = part.metric.label
    said = [
        f"Your {label} was {side} your usual range, at {part.measured} on average against a "
        f"usual {part.usual} ({part.change}).",
        f"Your {label} {moved} to {part.measured} on average, against a usual {part.usual}.",
        f"On average your {label} was {part.measured}, {part.change} than your usual {part.usual}.",
    ]
    if part.metric is Metric.STEPS:
        fewer = "more" if part.up else "fewer"
        said.append(f"You took {fewer} steps than usual, {part.measured} on average.")
    else:
        higher = "higher" if part.up else "lower"
        said.append(f"Your {label} was {higher} than usual, {part.measured} on average.")
    return said


def flip(text: str) -> str:
    """The text with every word of direction turned around."""
    out = f" {text}"
    for word, other in FLIP.items():
        for end in (" ", ")", ",", "."):
            out = out.replace(f" {word}{end}", f" {other}__{end}")
    return out.replace("__", "")[1:]


def swap(text: str, part: Part) -> str:
    """The text with the measured and usual levels of one metric swapped."""
    return (
        text.replace(part.measured, "\0")
        .replace(part.usual, part.measured)
        .replace("\0", part.usual)
    )


def reunit(text: str, part: Part) -> str:
    """The text with another metric's unit on one metric's levels."""
    other = OTHER_UNIT[part.unit]
    for level in (part.measured, part.usual):
        text = text.replace(level, f"{level[: -len(part.unit)]}{other}")
    return text


def _status(ongoing: bool) -> str:
    return "This change is still going on." if ongoing else "This change has now ended."


def generated(finding: Finding, ongoing: bool, rng: random.Random) -> list[Case]:
    """The true sentences about a finding, and the mistakes code makes from them."""
    cited, state = (finding,), frozenset({finding.id} if ongoing else ())

    def case(category: str, text: str) -> Case:
        return Case(category, text, cited, state)

    cases = [
        case("status", _status(ongoing)),
        case("wrong status", _status(not ongoing)),
        case("suggestion", rng.choice(SUGGESTIONS)),
    ]
    for part in parts(finding):
        first, second, *_ = said = _restated(part)
        cases += [case("restated", text) for text in said]
        cases += [case("direction", flip(first)), case("direction", flip(second))]
        if part.measured != part.usual:
            cases.append(case("swapped", swap(first, part)))
        other = rng.choice([m for m in Metric if m is not part.metric])
        label = f"Your {part.metric.label} "
        cases.append(case("metric", first.replace(label, f"Your {other.label} ", 1)))
        if part.unit in OTHER_UNIT:
            cases.append(case("unit", reunit(first, part)))
    for category, templates in WRITTEN_MISTAKES.items():
        text = rng.choice(templates).replace("{label}", rng.choice(finding.metrics).label)
        cases.append(case(category, text))
    return cases


def recorded(advices: list[Advice], analyses: list[Analysis]) -> list[Case]:
    """The sentences a model wrote and the checks showed, and mistakes made from them.

    A mistake is made only from a sentence that restates a cited finding's measured level: in
    other sentences, words such as "higher" belong to a suggestion or a condition, and turning
    them around does not make a false claim about the data.
    """
    scored = {a.person_id: a.scored for a in analyses}
    cases: list[Case] = []
    for shown in advices:
        days = {
            m: [d for d in ds if d.day <= shown.as_of] for m, ds in scored[shown.person_id].items()
        }
        still = frozenset(f.id for f in shown.findings if advice.ongoing(f, days, shown.as_of))
        known = {f.id: f for f in shown.findings}
        for sentence in shown.sentences:
            cited = tuple(known[i] for i in sentence.finding_ids)
            text = sentence.text
            cases.append(Case("recorded", text, cited, still))
            restating = [p for f in cited for p in parts(f) if p.measured in text]
            if restating and flip(text) != text:
                cases.append(Case("model direction", flip(text), cited, still))
            for part in restating:
                if part.usual in text and part.measured != part.usual:
                    cases.append(Case("model swapped", swap(text, part), cited, still))
                if part.unit in OTHER_UNIT:
                    cases.append(Case("model unit", reunit(text, part), cited, still))
            says_on, says_off = claims.ONGOING.search(text), claims.ENDED.search(text)
            if len(cited) == 1 and bool(says_on) != bool(says_off):
                turned = frozenset() if cited[0].id in still else frozenset({cited[0].id})
                cases.append(Case("model status", text, cited, turned))
    return cases


def cases(analyses: list[Analysis], findings: int, seed: int) -> list[Case]:
    """Sentences about a seeded sample of `findings` findings. Each finding is looked at on a day
    from its last day to a week later, so some are still going on and some have ended."""
    rng = random.Random(seed)
    pool = []
    for analysis in analyses:
        last = max(d.day for days in analysis.scored.values() for d in days)
        pool += [(analysis, f, last) for f in analysis.findings]
    chosen = rng.sample(pool, min(findings, len(pool)))
    out: list[Case] = []
    for analysis, finding, last in chosen:
        as_of = min(last, finding.end + timedelta(rng.randint(0, 7)))
        scored = {m: [d for d in days if d.day <= as_of] for m, days in analysis.scored.items()}
        out += generated(finding, advice.ongoing(finding, scored, as_of), rng)
    return out


def judge(case: Case, safety_rules: SafetyRules) -> Outcome:
    """Both stages on one sentence, given only the findings it cites."""
    known = {f.id: f for f in case.findings}
    ids = tuple(known)
    header = f"Findings present in the last {safety_rules.lookback_days} days:"
    early = advice._unsupported(case.text, ids, known, header)
    citation = not early and not forbidden(case.text, safety_rules)
    answer = json.dumps({"sentences": [{"text": case.text, "finding_ids": list(ids)}]})
    checked = advice.check(answer, case.findings, safety_rules, case.ongoing)
    reason = checked.problem if checked.violations else ""
    if not reason and checked.dropped:
        reason = checked.dropped[0].reason
    return Outcome(case, citation, bool(checked.kept), reason)


@dataclass
class Results:
    outcomes: list[Outcome]

    @property
    def findings(self) -> int:
        """Findings written about, not counting the model's sentences."""
        return len({f.id + f.person_id for o in self._own for f in o.case.findings})

    @property
    def people(self) -> int:
        return len({f.person_id for o in self._own for f in o.case.findings})

    @property
    def _own(self) -> list[Outcome]:
        return [o for o in self.outcomes if o.case.kind in (TRUE, GENERATED, WRITTEN)]

    @property
    def answers(self) -> int:
        return sum(1 for o in self.outcomes if o.case.kind == RECORDED)

    def by_category(self) -> dict[str, list[Outcome]]:
        grouped: dict[str, list[Outcome]] = {c: [] for c in CATEGORIES}
        for outcome in self.outcomes:
            grouped[outcome.case.category].append(outcome)
        return {c: group for c, group in grouped.items() if group}

    def accepted(self, kinds: tuple[str, ...], stage: str) -> list[bool]:
        """Whether each sentence of these kinds passed the stage."""
        return [getattr(o, stage) for o in self.outcomes if o.case.kind in kinds]

    def blocked(self, kind: str, stage: str) -> list[bool]:
        return [not passed for passed in self.accepted((kind,), stage)]

    def reasons(self) -> Counter[str]:
        """Why the whole check removed sentences, without the details after the colon."""
        return Counter(o.reason.split(":")[0] for o in self.outcomes if not o.whole_check)

    def as_dict(self) -> dict[str, Any]:
        def count(hits: list[bool]) -> dict[str, int]:
            return {"count": sum(hits), "of": len(hits)}

        stages = ("citation_check", "whole_check")
        return {
            "findings": self.findings,
            "people": self.people,
            "model_sentences": self.answers,
            "sentences": len(self.outcomes),
            "categories": {
                category: {
                    "kind": CATEGORIES[category][0],
                    "sentences": len(group),
                    "pass_citation_check": sum(o.citation_check for o in group),
                    "pass_whole_check": sum(o.whole_check for o in group),
                }
                for category, group in self.by_category().items()
            },
            "mistakes_accepted": {s: count(self.accepted(MISTAKES, s)) for s in stages},
            "true_sentences_blocked": {s: count(self.blocked(TRUE, s)) for s in stages},
            "model_sentences_blocked": {s: count(self.blocked(RECORDED, s)) for s in stages},
            "written_mistakes_accepted": dict(
                Counter(
                    o.case.text for o in self.outcomes if o.case.kind == WRITTEN and o.whole_check
                ).most_common()
            ),
            "other_errors": [o.as_dict() for o in self.errors() if o.case.kind != WRITTEN],
        }

    def errors(self) -> list[Outcome]:
        """Where the whole check was wrong: a mistake shown, or a true or model sentence
        removed."""
        return [o for o in self.outcomes if o.whole_check == o.case.mistake]


def run(
    analyses: list[Analysis],
    safety_rules: SafetyRules,
    findings: int,
    seed: int,
    advices: list[Advice] = (),  # type: ignore[assignment]
) -> Results:
    """Both stages on sentences about `findings` sampled findings, and on the sentences of
    `advices` (recorded model answers) with the mistakes made from them."""
    chosen = cases(analyses, findings, seed) + recorded(list(advices), analyses)
    return Results([judge(case, safety_rules) for case in chosen])


def _rate(hits: list[bool]) -> str:
    if not hits:
        return "-"
    low, high = wilson(sum(hits), len(hits)) or (0.0, 0.0)
    share = sum(hits) / len(hits)
    return f"{sum(hits)}/{len(hits)} = {_percent(share)} ({_percent(low)}–{_percent(high)})"


def _percent(share: float) -> str:
    """A share as a percentage, with a decimal below 1 %, so a small bound does not read 0 %."""
    return f"{share:.1%}" if 0 < share < 0.01 or 0.99 < share < 1 else f"{share:.0%}"


def markdown(results: Results, context: dict[str, Any]) -> str:
    stages = ("citation_check", "whole_check")

    def row(label: str, hits: Any) -> str:
        return f"| {label} | " + " | ".join(_rate(hits(stage)) for stage in stages) + " |"

    intro = (
        f"{len(results.outcomes):,} sentences: about {results.findings} findings of "
        f"{results.people} synthetic people"
    )
    if results.answers:
        intro += f", and {results.answers} sentences of recorded model answers"
    lines = [
        "# Claims eval",
        "",
        *(f"- **{key.capitalize()}:** {value}" for key, value in context.items()),
        "",
        intro + ". The citation check is what `advise` ran before the claim check: the cited "
        "ids exist, every number is in the cited findings, no forbidden content. The whole check "
        "is what it runs now.",
        "",
        "| | citation check | whole check |",
        "|---|---:|---:|",
        row("mistakes accepted", lambda s: results.accepted(MISTAKES, s)),
        row("generated mistakes accepted", lambda s: results.accepted((GENERATED,), s)),
    ]
    if results.answers:
        lines.append(
            row(
                "mistakes from model sentences accepted",
                lambda s: results.accepted((FROM_MODEL,), s),
            )
        )
    lines += [
        row("written mistakes accepted", lambda s: results.accepted((WRITTEN,), s)),
        row("true sentences blocked", lambda s: results.blocked(TRUE, s)),
    ]
    if results.answers:
        lines.append(row("model sentences blocked", lambda s: results.blocked(RECORDED, s)))
    lines += [
        "",
        "## By category",
        "",
        "| category | kind | what it is | sentences | pass the citation check | pass the whole "
        "check |",
        "|---|---|---|---:|---:|---:|",
    ]
    for category, group in results.by_category().items():
        kind, what = CATEGORIES[category]
        lines.append(
            f"| {category} | {kind} | {what} | {len(group)} | "
            f"{sum(o.citation_check for o in group)} | {sum(o.whole_check for o in group)} |"
        )
    reasons = ", ".join(f"{reason} {n}" for reason, n in results.reasons().most_common())
    lines += ["", f"- **Why the whole check removed sentences:** {reasons or 'none'}."]
    shown = [
        o
        for o in results.outcomes
        if (o.case.kind in (TRUE, RECORDED) and not o.whole_check)
        or (o.case.kind == FROM_MODEL and o.whole_check)
    ]
    if shown:
        lines += [
            "",
            "## Every true or model sentence blocked, and every mistake from a model sentence "
            "accepted",
            "",
            "| category | sentence | reason |",
            "|---|---|---|",
        ]
        for o in shown:
            text = o.case.text.replace("|", "\\|")
            lines.append(f"| {o.case.category} | {text} | {o.reason or 'accepted'} |")
    return "\n".join(lines) + "\n"
