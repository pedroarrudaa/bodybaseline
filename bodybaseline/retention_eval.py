"""Retention eval: how many days of history the advice needs.

For every person and day of a synthetic cohort, the advice is made twice: from all the data up to
that day, and from only the last N days of it, as if everything older had been pruned. The two
are compared on what the person would be shown: the path (escalation, no recent finding, or a
model call) and, when a model is called, the exact prompt it would get. A day counts only when
its history is longer than N days, so that keeping N days removed something.

No model is asked. Days of one person are not independent of each other, so the counts are given
without an interval, next to the number of people they come from.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from bodybaseline import daily
from bodybaseline.advice import ESCALATION, FALLBACK, NO_FINDINGS, Advice, advise
from bodybaseline.daily import Observation
from bodybaseline.findings import analyse_person
from bodybaseline.rules import Rules
from bodybaseline.safety import SafetyRules

MODEL = "model"
LABELS = {ESCALATION: "escalation", NO_FINDINGS: "no recent finding", MODEL: "model"}


@dataclass(frozen=True, slots=True)
class Shown:
    """What a person would be shown on one day: the path, and the prompt when a model is asked."""

    path: str
    prompt: str = ""


def shown_of(result: Advice) -> Shown:
    """What a person is shown with this advice: its path, and the prompt when a model is asked."""
    return Shown(MODEL, result.prompt) if result.kind == FALLBACK else Shown(result.kind)


def shown(
    observations: list[Observation],
    person_id: str,
    rules: Rules,
    safety_rules: SafetyRules,
    day: date,
) -> Shown:
    """What the person would be shown on `day`, from these observations alone."""
    analysis = analyse_person(person_id, daily.group(observations)[person_id], rules)
    return shown_of(advise(analysis, rules, safety_rules, None, day))


@dataclass
class Kept:
    """The comparison for one number of days kept."""

    keep_days: int
    compared: int = 0
    same: int = 0
    changes: Counter[tuple[str, str]] = field(default_factory=Counter)
    other_prompt: int = 0
    people: int = 0
    people_changed: set[str] = field(default_factory=set)

    @property
    def different(self) -> int:
        return self.compared - self.same

    def lost(self, path: str) -> int:
        """Days on which the full history took `path` and the shorter one did not."""
        return sum(n for (full, kept), n in self.changes.items() if full == path != kept)

    def added(self, path: str) -> int:
        return sum(n for (full, kept), n in self.changes.items() if kept == path != full)

    def as_dict(self) -> dict[str, Any]:
        return {
            "keep_days": self.keep_days,
            "people": self.people,
            "person_days_compared": self.compared,
            "same": self.same,
            "different": self.different,
            "people_with_a_difference": len(self.people_changed),
            "escalations_lost": self.lost(ESCALATION),
            "escalations_added": self.added(ESCALATION),
            "model_calls_lost": self.lost(MODEL),
            "model_calls_added": self.added(MODEL),
            "same_path_other_prompt": self.other_prompt,
            "path_changes": [
                {"full": LABELS[full], "kept": LABELS[kept], "person_days": n}
                for (full, kept), n in sorted(self.changes.items())
            ],
        }


def compare(
    observations: list[Observation],
    rules: Rules,
    safety_rules: SafetyRules,
    keep_days: list[int],
) -> list[Kept]:
    """For each number of days in `keep_days`, every person-day whose history is longer than
    that, with the advice from all of it and from only the last days of it."""
    results = [Kept(n) for n in sorted(set(keep_days))]
    by_person: dict[str, list[Observation]] = {}
    for o in observations:
        by_person.setdefault(o.person_id, []).append(o)
    for person_id, rows in sorted(by_person.items()):
        first, last = min(o.day for o in rows), max(o.day for o in rows)
        every = [first + timedelta(i) for i in range((last - first).days + 1)]
        full_analysis = analyse_person(person_id, daily.group(rows)[person_id], rules)
        full = {
            day: shown_of(advise(full_analysis, rules, safety_rules, None, day)) for day in every
        }
        for kept in results:
            days = [d for d in every if (d - first).days + 1 > kept.keep_days]
            kept.people += bool(days)
            for day in days:
                start = day - timedelta(kept.keep_days - 1)
                recent = [o for o in rows if start <= o.day <= day]
                short = shown(recent, person_id, rules, safety_rules, day)
                kept.compared += 1
                if short == full[day]:
                    kept.same += 1
                    continue
                kept.people_changed.add(person_id)
                if short.path == full[day].path:
                    kept.other_prompt += 1
                else:
                    kept.changes[(full[day].path, short.path)] += 1
    return results


def _share(part: int, whole: int) -> str:
    return f"{part:,} ({part / whole:.1%})" if whole else "-"


def markdown(results: list[Kept], context: dict[str, Any]) -> str:
    lines = [
        "# Retention eval",
        "",
        *(f"- **{key.capitalize()}:** {value}" for key, value in context.items()),
        "",
        "For each person and day, the advice from all the data up to that day is compared with "
        "the advice from only the last N days of it, as if everything older had been pruned. A "
        "day counts only when its history is longer than N days. The advice is the same when the "
        "path is the same and, when a model is asked, the prompt is the same, so the person is "
        "shown the same thing. Days of one person are not independent, so no interval is given; "
        "the people column says how many people the differences come from.",
        "",
        "| days kept | person-days compared | same advice | different | people with a "
        "difference | escalations lost | model calls lost | model calls added | same path, "
        "other prompt |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for kept in results:
        lines.append(
            f"| {kept.keep_days} | {kept.compared:,} | {_share(kept.same, kept.compared)} | "
            f"{_share(kept.different, kept.compared)} | {len(kept.people_changed)} of "
            f"{kept.people} | {kept.lost(ESCALATION)} | {kept.lost(MODEL)} | "
            f"{kept.added(MODEL)} | {kept.other_prompt} |"
        )
    clean = [k.keep_days for k in results if k.compared and not k.different]
    lines += [
        "",
        f"- **Shortest limit measured with no difference:** {min(clean)} days."
        if clean
        else "- **Shortest limit measured with no difference:** none of the limits measured.",
        "- **Escalations lost** are days on which all the data gave the fixed escalation message "
        "and the shorter history did not. **Model calls lost** are days on which all the data "
        "had a recent finding to send to a model and the shorter history did not.",
    ]
    changed = [k for k in results if k.changes]
    if changed:
        lines += [
            "",
            "## Path changes",
            "",
            "| days kept | all the data | last days only | person-days |",
            "|---:|---|---|---:|",
        ]
        for kept in changed:
            for (full, short), n in sorted(kept.changes.items()):
                lines.append(f"| {kept.keep_days} | {LABELS[full]} | {LABELS[short]} | {n:,} |")
    return "\n".join(lines) + "\n"
