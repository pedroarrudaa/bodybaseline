"""Live updates eval: synthetic people whose data arrives day by day, on time or late and revised.

Each person gets one update a day: the rows the source holds at that moment for the last
`fetch_days` days, merged with `update`. The same people run in two ways:

- on time: every value arrives on its own day, with its final value;
- late and revised: a share of values arrives 1 to `max_delay` days after its day, and a share
  first arrives with a provisional value, which is revised 1 or 2 days later.

The shares are assumptions of this eval, not measured on real devices. Counted: updates that
changed rows; model calls when the prompt changed, against a model call on every update that
brought new rows while a model was needed; findings and red flags that appeared, moved to another
first day, or were taken back; whether the end state equals computing everything at once; and the
time each update took.
"""

from __future__ import annotations

import dataclasses
import random
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from bodybaseline import update
from bodybaseline.daily import Observation
from bodybaseline.evaluate import MONTH_DAYS
from bodybaseline.retention_eval import MODEL
from bodybaseline.rules import Rules
from bodybaseline.safety import SafetyRules, red_flags

Period = tuple[str, date, date]
"""What a finding or a red flag is, for telling a moved one from a new one: its kind or rule,
first day and last day."""

SORTED = ("appeared", "moved", "taken_back")


@dataclass(frozen=True)
class Arrivals:
    """How data arrives: the share of values that come late and how late at most, and the share
    that first come with a provisional value, how far it may be from the final one, and how many
    days later the final one comes at most."""

    late: float = 0.0
    max_delay: int = 4
    revised: float = 0.0
    spread: float = 0.15
    revise_delay: int = 2

    def describe(self) -> str:
        if not self.late and not self.revised:
            return "every value on its own day, final"
        return (
            f"{self.late:.0%} of values 1 to {self.max_delay} days late; {self.revised:.0%} first "
            f"with a provisional value within {self.spread:.0%}, revised 1 to "
            f"{self.revise_delay} days later"
        )


@dataclass(frozen=True, slots=True)
class Arrival:
    """One value: the day it first arrives, the provisional value it has then if it is revised
    later, and the day its final value arrives."""

    obs: Observation
    first: date
    final: date
    provisional: float | None = None


def arrivals(observations: list[Observation], how: Arrivals, rng: random.Random) -> list[Arrival]:
    out = []
    for o in sorted(observations, key=lambda o: (o.day, o.metric.value)):
        delay = rng.randint(1, how.max_delay) if rng.random() < how.late else 0
        first = o.day + timedelta(delay)
        if rng.random() < how.revised:
            value = o.value * (1 + rng.uniform(-how.spread, how.spread))
            later = first + timedelta(rng.randint(1, how.revise_delay))
            out.append(Arrival(o, first, later, value))
        else:
            out.append(Arrival(o, first, first))
    return out


def held(found: list[Arrival], day: date, start: date) -> list[Observation]:
    """What the source holds on `day` for the days from `start` to `day`."""
    out = []
    for a in found:
        if a.first <= day and start <= a.obs.day <= day:
            if a.provisional is not None and a.final > day:
                out.append(dataclasses.replace(a.obs, value=a.provisional))
            else:
                out.append(a.obs)
    return out


def sort_out(gone: list[Period], new: list[Period]) -> tuple[int, int, int]:
    """The findings or red flags one update removed and added, as (appeared, moved, taken back).
    One is named by its kind and start day, so a late or revised value that moves the start
    removes one name and adds another. A removed one paired with an added one of the same kind
    over overlapping days has moved; a removed one left unpaired has been taken back. Each is
    paired once at most, so appeared minus taken back is always the change in how many there
    are."""

    def same(a: Period, b: Period) -> bool:
        return a[0] == b[0] and a[1] <= b[2] and b[1] <= a[2]

    free = list(new)
    moved = 0
    for g in gone:
        match = next((n for n in free if same(g, n)), None)
        if match is not None:
            free.remove(match)
            moved += 1
    return len(new) - moved, moved, len(gone) - moved


def _add(a: tuple[int, int, int], b: tuple[int, int, int]) -> tuple[int, int, int]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _findings(state: update.State | None, ids: list[str]) -> list[Period]:
    if state is None or not ids:
        return []
    wanted = set(ids)
    return [(f.label, f.start, f.end) for f in state.analysis.findings if f.id in wanted]


def _flags(state: update.State | None, ids: list[str], safety_rules: SafetyRules) -> list[Period]:
    if state is None or not ids:
        return []
    wanted = set(ids)
    return [
        (f.rule.id, f.start, f.end)
        for f in red_flags(state.analysis.scored, safety_rules)
        if update.flag_id(f) in wanted
    ]


@dataclass
class Run:
    """One way of arriving, over every person."""

    name: str
    how: Arrivals
    people: int = 0
    person_days: int = 0
    updates: int = 0
    changed: int = 0
    calls_needed: int = 0
    calls_every: int = 0
    findings: tuple[int, int, int] = (0, 0, 0)
    flags: tuple[int, int, int] = (0, 0, 0)
    equal_end: int = 0
    seconds: list[float] = field(default_factory=list)

    @property
    def person_months(self) -> float:
        return self.person_days / MONTH_DAYS

    def per_month(self, n: int) -> float:
        return n / self.person_months if self.person_days else 0.0

    @property
    def saved(self) -> float:
        return 1 - self.calls_needed / self.calls_every if self.calls_every else 0.0

    def ms(self, q: float) -> float:
        if not self.seconds:
            return 0.0
        ordered = sorted(self.seconds)
        return 1000 * ordered[min(len(ordered) - 1, int(q * len(ordered)))]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "arrivals": self.how.describe(),
            "people": self.people,
            "person_months": round(self.person_months, 1),
            "updates": self.updates,
            "updates_that_changed_rows": self.changed,
            "model_calls_when_the_prompt_changed": self.calls_needed,
            "model_calls_on_every_update_with_new_rows": self.calls_every,
            "calls_saved": round(self.saved, 4),
            "findings": dict(zip(SORTED, self.findings, strict=True)),
            "red_flags": dict(zip(SORTED, self.flags, strict=True)),
            "end_state_equal_to_computing_at_once": self.equal_end,
            "update_ms_median": round(1000 * statistics.median(self.seconds), 2)
            if self.seconds
            else None,
            "update_ms_p95": round(self.ms(0.95), 2),
        }


def simulate(
    person_id: str,
    observations: list[Observation],
    how: Arrivals,
    fetch_days: int,
    rules: Rules,
    safety_rules: SafetyRules,
    seed: int,
    run: Run,
) -> None:
    """One person, one update a day until every value has arrived in its final form."""
    found = arrivals(observations, how, random.Random(f"{seed}:{person_id}"))
    first = min(o.day for o in observations)
    last = max(a.final for a in found)
    current: list[Observation] = []
    state = None
    day = first
    while day <= last:
        start = day - timedelta(fetch_days - 1)
        new = held(found, day, start)
        before = state
        began = time.perf_counter()
        current, changes, state = update.step(
            current, new, person_id, start, day, rules, safety_rules, before=before
        )
        run.seconds.append(time.perf_counter() - began)
        run.updates += 1
        if changes.data_changed:
            run.changed += 1
            if changes.after is not None and changes.after.path == MODEL:
                run.calls_every += 1
        run.calls_needed += changes.model_needed
        findings = sort_out(
            _findings(before, changes.gone_findings), _findings(state, changes.new_findings)
        )
        flags = sort_out(
            _flags(before, changes.gone_flags, safety_rules),
            _flags(state, changes.new_flags, safety_rules),
        )
        run.findings = _add(run.findings, findings)
        run.flags = _add(run.flags, flags)
        day += timedelta(1)

    def key(o: Observation) -> tuple[date, str]:
        return (o.day, o.metric.value)

    at_once = update.state(observations, person_id, rules, safety_rules)
    same_data = sorted(current, key=key) == sorted(observations, key=key)
    run.equal_end += same_data and state == at_once
    run.people += 1
    run.person_days += (max(o.day for o in observations) - first).days + 1


def measure(
    observations: list[Observation],
    rules: Rules,
    safety_rules: SafetyRules,
    late: Arrivals,
    fetch_days: int = 7,
    seed: int = 1,
) -> list[Run]:
    by_person: dict[str, list[Observation]] = {}
    for o in observations:
        by_person.setdefault(o.person_id, []).append(o)
    runs = [Run("on time", Arrivals()), Run("late and revised", late)]
    for run in runs:
        for person_id, rows in sorted(by_person.items()):
            simulate(person_id, rows, run.how, fetch_days, rules, safety_rules, seed, run)
    return runs


def markdown(runs: list[Run], context: dict[str, Any]) -> str:
    def cells(get: Any) -> str:
        return " | ".join(get(r) for r in runs)

    def sorted_out(what: str, counts: list[tuple[int, int, int]]) -> list[str]:
        hows = ("that appeared", "moved", "taken back later")
        return [
            f"| {what} {how} | " + " | ".join(f"{c[i]:,}" for c in counts) + " |"
            for i, how in enumerate(hows)
        ]

    lines = [
        "# Live updates eval",
        "",
        *(f"- **{key.capitalize()}:** {value}" for key, value in context.items()),
        "",
        "Each person gets one update a day: the rows the source holds at that moment for the "
        "last days, merged with `update`, until every value has arrived in its final form. The "
        "shares of late and revised values are assumptions of this eval, not measured on real "
        "devices.",
        "",
        f"| | {cells(lambda r: r.name)} |",
        "|---|" + "---:|" * len(runs),
        f"| how values arrive | {cells(lambda r: r.how.describe())} |",
        f"| people, person-months | {cells(lambda r: f'{r.people}, {r.person_months:,.1f}')} |",
        f"| updates | {cells(lambda r: f'{r.updates:,}')} |",
        f"| updates that changed rows | {cells(lambda r: f'{r.changed:,}')} |",
        "| model calls on every update with new rows while a model is needed | "
        + cells(lambda r: f"{r.calls_every:,} ({r.per_month(r.calls_every):.2f} per person-month)")
        + " |",
        "| model calls only when the prompt changed | "
        + cells(
            lambda r: f"{r.calls_needed:,} ({r.per_month(r.calls_needed):.2f} per person-month)"
        )
        + " |",
        f"| model calls saved | {cells(lambda r: f'{r.saved:.1%}')} |",
        *sorted_out("findings", [r.findings for r in runs]),
        *sorted_out("red flags", [r.flags for r in runs]),
        "| end state equal to computing everything at once | "
        + cells(lambda r: f"{r.equal_end} of {r.people}")
        + " |",
        "| time per update, median and 95th percentile | "
        + cells(lambda r: f"{1000 * statistics.median(r.seconds):.1f} ms, {r.ms(0.95):.1f} ms")
        + " |",
        "",
        "- **Model calls only when the prompt changed** is what `update` allows: the prompt holds "
        "the findings and not the date, so while it stays the same the last answer still stands.",
        "- **Moved** findings and red flags are the same one with another first day: a value that "
        "came late or was revised changed where it begins. **Taken back** ones were shown by an "
        "update and removed by a later one, with none of the same kind over the same days in "
        "their place. A red flag gives the fixed escalation message while it is recent.",
        "- **Time per update** is merging the rows and computing the person once; the state the "
        "previous update left is reused as the state before.",
    ]
    return "\n".join(lines) + "\n"
