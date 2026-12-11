"""Live updates: new rows for one person and one period, merged into a daily file, and what they
changed.

Wearable data arrives late and is sometimes revised: a night synced two days later, a value
recomputed by the provider. `update` takes the rows a fetch returned for one person and one
period, and makes the period hold exactly those rows. A value that is new is added, a value that
differs replaces the old one, and a value that is gone at the source is removed here too. The rest
of the file stays as it was, byte for byte.

Then the person is computed again, all of their days. That takes milliseconds, and comparing the
result before and after gives exactly what changed, with no rule about how far a new value
reaches: a value moves its own day and the baselines of the days after it, and a finding can
grow, shrink, appear or go. The step that costs money is the model: the advice needs one again
only when the prompt the model would see is different.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from bodybaseline import daily, store
from bodybaseline.advice import advise
from bodybaseline.daily import DataError, Metric, Observation
from bodybaseline.findings import Analysis, analyse_person
from bodybaseline.retention_eval import LABELS, MODEL, Shown, shown_of
from bodybaseline.rules import Rules
from bodybaseline.safety import RedFlag, SafetyRules, red_flags

Key = tuple[date, Metric]

UNCHANGED = "unchanged"
NO_DATA = "no data"


@dataclass(frozen=True)
class State:
    """One person computed from their data: every scored day, finding and red flag, and the
    advice on their last day with data."""

    analysis: Analysis
    flags: frozenset[str]
    shown: Shown


@dataclass
class Changes:
    """What an update changed for one person: rows, days, findings, red flags and advice. It
    holds ids, days and counts, never a value."""

    person_id: str
    start: date
    end: date
    added: int = 0
    changed: int = 0
    removed: int = 0
    same: int = 0
    days: dict[Metric, list[date]] = field(default_factory=dict)
    new_findings: list[str] = field(default_factory=list)
    changed_findings: list[str] = field(default_factory=list)
    gone_findings: list[str] = field(default_factory=list)
    new_flags: list[str] = field(default_factory=list)
    gone_flags: list[str] = field(default_factory=list)
    before: Shown | None = None
    after: Shown | None = None

    @property
    def data_changed(self) -> bool:
        return bool(self.added or self.changed or self.removed)

    @property
    def advice(self) -> str:
        """`unchanged` when the person would be shown the same thing, `no data` when nothing of
        them is left, or the new path: escalation, no recent finding, or model."""
        if self.after is None:
            return NO_DATA
        if self.after == self.before:
            return UNCHANGED
        return LABELS[self.after.path]

    @property
    def model_needed(self) -> bool:
        """A model has to be asked again: what it would see is not what it saw last time."""
        return self.advice == LABELS[MODEL]

    def as_dict(self) -> dict[str, Any]:
        return {
            "person_id": self.person_id,
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "rows": {
                "added": self.added,
                "changed": self.changed,
                "removed": self.removed,
                "same": self.same,
            },
            "days_with_another_result": {
                metric.value: [d.isoformat() for d in days] for metric, days in self.days.items()
            },
            "findings": {
                "new": self.new_findings,
                "changed": self.changed_findings,
                "no_longer_found": self.gone_findings,
            },
            "red_flags": {"new": self.new_flags, "no_longer_found": self.gone_flags},
            "advice_before": LABELS[self.before.path] if self.before else None,
            "advice_after": LABELS[self.after.path] if self.after else None,
            "advice": self.advice,
            "model_needed": self.model_needed,
        }

    def lines(self) -> list[str]:
        """What changed, in words: counts, days, ids and the advice path, never a value."""
        days = "none"
        if self.days:
            days = "; ".join(
                f"{metric.label} {len(ds)} "
                + (f"({ds[0]} to {ds[-1]})" if len(ds) > 1 else f"({ds[0]})")
                for metric, ds in self.days.items()
            )
        return [
            f"{self.person_id}, {self.start} to {self.end}: {self.added} rows added, "
            f"{self.changed} changed, {self.removed} removed, {self.same} the same",
            f"days with another result: {days}",
            f"findings: {_listed(self.new_findings, 'new')}; "
            f"{_listed(self.changed_findings, 'changed')}; "
            f"{_listed(self.gone_findings, 'no longer found')}",
            f"red flags: {_listed(self.new_flags, 'new')}; "
            f"{_listed(self.gone_flags, 'no longer found')}",
            f"advice: {ADVICE_NOW[self.advice]}",
        ]


ADVICE_NOW = {
    UNCHANGED: "unchanged; the last advice still stands",
    NO_DATA: "none; no data is left for this person",
    LABELS[MODEL]: "a model is needed again; what it would see changed",
    "escalation": "now the escalation message",
    "no recent finding": "now the message for no recent finding",
}


def _listed(ids: list[str], word: str) -> str:
    return f"{len(ids)} {word} ({', '.join(ids)})" if ids else f"none {word}"


def state(
    observations: Sequence[Observation], person_id: str, rules: Rules, safety_rules: SafetyRules
) -> State | None:
    """The person computed from these observations, or None when there are none."""
    if not observations:
        return None
    analysis = analyse_person(person_id, daily.group(observations)[person_id], rules)
    flags = frozenset(flag_id(f) for f in red_flags(analysis.scored, safety_rules))
    return State(analysis, flags, shown_of(advise(analysis, rules, safety_rules, None)))


def flag_id(flag: RedFlag) -> str:
    """A red flag's name: its rule and the day it was confirmed."""
    return f"{flag.rule.id}@{flag.confirmed_on}"


def _days(before: State | None, after: State | None) -> dict[Metric, list[date]]:
    """For each metric, the days whose scored result is not the same before and after."""
    old = before.analysis.scored if before else {}
    new = after.analysis.scored if after else {}
    out = {}
    for metric in sorted(set(old) | set(new), key=lambda m: m.value):
        a = {d.day: d for d in old.get(metric, [])}
        b = {d.day: d for d in new.get(metric, [])}
        days = sorted(day for day in set(a) | set(b) if a.get(day) != b.get(day))
        if days:
            out[metric] = days
    return out


def compare(
    current: Sequence[Observation],
    new: Sequence[Observation],
    person_id: str,
    start: date,
    end: date,
    rules: Rules,
    safety_rules: SafetyRules,
) -> tuple[list[Observation], Changes]:
    """The data with the person's period replaced by `new`, and what that changes."""
    merged, changes, _ = step(current, new, person_id, start, end, rules, safety_rules)
    return merged, changes


def step(
    current: Sequence[Observation],
    new: Sequence[Observation],
    person_id: str,
    start: date,
    end: date,
    rules: Rules,
    safety_rules: SafetyRules,
    before: State | None = None,
) -> tuple[list[Observation], Changes, State | None]:
    """`compare`, also giving the person's state after the change. `before`, when given, is the
    state `current` gives, so that it is not computed again: an update can pass on the state the
    previous one left."""
    if start > end:
        raise DataError("--from is after --to")
    others = sum(1 for o in new if o.person_id != person_id)
    if others:
        raise DataError(f"{others} new rows are for another person than {person_id}")
    outside = sum(1 for o in new if not start <= o.day <= end)
    if outside:
        raise DataError(f"{outside} new rows are outside {start} to {end}")

    def inside(o: Observation) -> bool:
        return o.person_id == person_id and start <= o.day <= end

    old: dict[Key, Observation] = {(o.day, o.metric): o for o in current if inside(o)}
    incoming: dict[Key, Observation] = {(o.day, o.metric): o for o in new}
    changes = Changes(person_id, start, end)
    changes.added = len(incoming.keys() - old.keys())
    changes.removed = len(old.keys() - incoming.keys())
    both = incoming.keys() & old.keys()
    changes.changed = sum(1 for k in both if incoming[k] != old[k])
    changes.same = len(both) - changes.changed

    merged = [o for o in current if not inside(o)] + list(new)
    if before is None:
        mine = [o for o in current if o.person_id == person_id]
        before = state(mine, person_id, rules, safety_rules)
    after = state([o for o in merged if o.person_id == person_id], person_id, rules, safety_rules)
    changes.days = _days(before, after)
    found_before = {f.id: f for f in before.analysis.findings} if before else {}
    found_after = {f.id: f for f in after.analysis.findings} if after else {}
    changes.new_findings = sorted(found_after.keys() - found_before.keys())
    changes.gone_findings = sorted(found_before.keys() - found_after.keys())
    changes.changed_findings = sorted(
        i for i in found_after.keys() & found_before.keys() if found_after[i] != found_before[i]
    )
    flags_before = before.flags if before else frozenset()
    flags_after = after.flags if after else frozenset()
    changes.new_flags = sorted(flags_after - flags_before)
    changes.gone_flags = sorted(flags_before - flags_after)
    changes.before = before.shown if before else None
    changes.after = after.shown if after else None
    return merged, changes, after


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


def apply(
    path: str | Path,
    new: Sequence[Observation],
    start: date,
    end: date,
    rules: Rules,
    safety_rules: SafetyRules,
    person_id: str | None = None,
    dry_run: bool = False,
) -> Changes:
    """Replace the person's rows from `start` to `end` in the daily file at `path` with `new`,
    and say what changed. The file is written only when a row changed, in one step, after the new
    file has been read back and found to hold exactly what was meant."""
    path = Path(path)
    if not path.exists():
        raise DataError(f"no such file: {path}; make the first one with fetch")
    if person_id is None:
        people = {o.person_id for o in new}
        if len(people) != 1:
            raise DataError("the new rows are for no person or for several; give --person")
        (person_id,) = people
    csv_file = path.suffix.lower() == ".csv"
    if csv_file:  # what the file will hold: values rounded as a CSV keeps them
        new = [dataclasses.replace(o, value=round(o.value, 3)) for o in new]
    current = daily.read(path)
    merged, changes = compare(current, new, person_id, start, end, rules, safety_rules)
    if dry_run or not changes.data_changed:
        return changes

    expected = sorted(merged, key=lambda o: (o.person_id, o.day, o.metric.value))

    def check(written: Path) -> None:
        if daily.read(written) != expected:
            raise DataError(f"{path}: the new file does not read back as meant; nothing changed")

    def mine(person: str, day: str) -> bool:
        when = _day(day)
        return person.strip() == person_id and when is not None and start <= when <= end

    rows = sorted(new, key=lambda o: (o.day, o.metric.value))
    if csv_file:
        store.rewrite_csv(
            path,
            lambda row: mine(row.get("person_id", ""), row.get("day", "")),
            [daily.csv_row(o) for o in rows],
            check,
        )
    else:
        document = json.loads(path.read_text(encoding="utf-8"))
        kept = [
            r
            for r in document["observations"]
            if not (
                isinstance(r, dict) and mine(str(r.get("person_id", "")), str(r.get("day", "")))
            )
        ]
        document["observations"] = kept + [o.as_dict() for o in rows]
        store.replace(path, json.dumps(document, indent=1) + "\n", check)
    return changes
