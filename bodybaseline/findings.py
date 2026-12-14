"""Findings: deviations from a person's own baseline that last, each with the data behind it.

This step is deterministic and involves no model: the same data and rules always give the same
findings. A finding describes the data. It never names a cause, a condition or a diagnosis.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from bodybaseline import display
from bodybaseline.baseline import ScoredDay, score_person
from bodybaseline.daily import Metric, Observation, Series, group
from bodybaseline.rules import MetricRules, PatternRules, Rules

# The JSON that `bodybaseline findings --json` writes.
FINDINGS_SCHEMA = "bodybaseline.findings/1"


@dataclass(frozen=True, slots=True)
class Evidence:
    """One data point behind a finding: the value, the person's usual level, and the distance in
    spreads."""

    day: date
    metric: Metric
    value: float
    usual: float
    z: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "metric": self.metric.value,
            "value": self.value,
            "unit": self.metric.unit,
            "usual": round(self.usual, 2),
            "spreads": round(self.z, 2),
        }


@dataclass(frozen=True, slots=True)
class Described:
    """One metric of a finding, as data: its mean value and usual level over the evidence. The
    summary is written from it and the claims check reads it, so the check never parses the
    summary's wording."""

    metric: Metric
    value: float
    usual: float
    scale: str

    @property
    def up(self) -> bool:
        return self.value > self.usual

    @property
    def shown(self) -> str:
        """The value as the person reads it, rounded the same way."""
        return display.value(self.metric, self.value)

    @property
    def shown_usual(self) -> str:
        return display.value(self.metric, self.usual)

    @property
    def shown_change(self) -> str:
        return display.change(self.metric, self.value, self.usual, self.scale)

    def text(self, named: bool) -> str:
        text = f"{self.shown} on average against a usual {self.shown_usual} ({self.shown_change})"
        return f"{self.metric.label} {text}" if named else text


@dataclass(frozen=True)
class Finding:
    """A lasting deviation. `confirmed_on` is the day the rule was met: the first day a product
    could show it, and the day detection delay is measured from."""

    id: str
    person_id: str
    kind: str
    metrics: tuple[Metric, ...]
    direction: str
    start: date
    end: date
    confirmed_on: date
    days: int
    strength: float
    evidence: tuple[Evidence, ...]
    summary: str
    # Each metric as data; not in `as_dict`, where the summary and the evidence carry the same.
    described: tuple[Described, ...] = ()

    @property
    def label(self) -> str:
        """`resting_heart_rate_high` for a deviation, the pattern kind for a pattern."""
        return self.id.split("@", 1)[0]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "person_id": self.person_id,
            "kind": self.kind,
            "metrics": [m.value for m in self.metrics],
            "direction": self.direction,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "confirmed_on": self.confirmed_on.isoformat(),
            "days": self.days,
            "strength": self.strength,
            "summary": self.summary,
            "evidence": [e.as_dict() for e in self.evidence],
        }


@dataclass
class Analysis:
    """Everything computed for one person: the scored days and the findings."""

    person_id: str
    scored: dict[Metric, list[ScoredDay]]
    findings: list[Finding]


def _beyond(z: float, concern: str, threshold: float) -> bool:
    return z >= threshold if concern == "high" else z <= -threshold


def runs(
    flags: Sequence[tuple[date, bool | None]], min_days: int, max_gap_days: int
) -> list[list[date]]:
    """Runs of flagged days, in order.

    `flags` holds one entry per day with data: True for a deviating day, False for a day inside
    the usual range, None for a day without a score. A day inside the usual range ends a run. Days
    without data or without a score may sit inside a run, up to `max_gap_days` calendar days.
    """
    found: list[list[date]] = []
    current: list[date] = []
    for day, flag in flags:
        if flag is True:
            if current and (day - current[-1]).days - 1 > max_gap_days:
                found.append(current)
                current = []
            current.append(day)
        elif flag is False and current:
            found.append(current)
            current = []
    if current:
        found.append(current)
    return [run for run in found if len(run) >= min_days]


def _days(count: int) -> str:
    return f"{count} day" if count == 1 else f"{count} days"


def _describe(metric: Metric, points: list[Evidence], scale: str) -> Described:
    value = statistics.mean(p.value for p in points)
    usual = statistics.mean(p.usual for p in points)
    return Described(metric, value, usual, scale)


def summarize(
    description: str, days: int, start: date, end: date, described: Sequence[Described]
) -> str:
    """The sentence a person reads, written from the described metrics."""
    named = len(described) > 1
    parts = "; ".join(d.text(named) for d in described)
    return (
        f"{description[0].upper()}{description[1:]} on {_days(days)} between {start} and "
        f"{end}: {parts}."
    )


def _finding(
    person_id: str,
    kind: str,
    metrics: tuple[Metric, ...],
    direction: str,
    run: list[date],
    min_days: int,
    index: dict[Metric, dict[date, ScoredDay]],
    description: str,
    lookback: int = 0,
) -> Finding:
    """Build a finding from a run. With `lookback`, the evidence also covers the days that fed
    the average of the first flagged day."""
    if lookback:
        first = run[0] - timedelta(lookback)
        days = sorted({d for m in metrics for d in index[m] if first <= d <= run[-1]})
    else:
        days = run
    evidence = tuple(
        Evidence(day, metric, point.value, point.usual, point.z)
        for day in days
        for metric in metrics
        if (point := index[metric].get(day)) is not None
        and point.z is not None
        and point.usual is not None
    )
    start, end = evidence[0].day, run[-1]
    label = f"{metrics[0].value}_{direction}" if kind == "deviation" else kind
    described = tuple(
        _describe(m, [e for e in evidence if e.metric is m], index[m][run[0]].scale)
        for m in metrics
    )
    counted = len({e.day for e in evidence})
    summary = summarize(description, counted, start, end, described)
    return Finding(
        id=f"{label}@{start.isoformat()}",
        person_id=person_id,
        kind=kind,
        metrics=metrics,
        direction=direction,
        start=start,
        end=end,
        confirmed_on=run[min_days - 1],
        days=counted,
        strength=round(statistics.mean(abs(e.z) for e in evidence), 2),
        evidence=evidence,
        summary=summary,
        described=described,
    )


def _metric_flags(days: list[ScoredDay], rules: MetricRules) -> list[tuple[date, bool | None]]:
    """A flag per day. With `average_days` above 1, the flag uses the mean score of the scored
    days in that many calendar days ending on the day, for changes that accumulate (sleep debt).
    At least half of those days must have a score."""
    flags: list[tuple[date, bool | None]] = []
    for index, day in enumerate(days):
        if day.z is None:
            flags.append((day.day, None))
            continue
        if rules.average_days <= 1:
            flags.append((day.day, _beyond(day.z, rules.concern, rules.threshold)))
            continue
        recent = [
            d.z
            for d in days[max(0, index - rules.average_days + 1) : index + 1]
            if d.z is not None and (day.day - d.day).days < rules.average_days
        ]
        if len(recent) * 2 < rules.average_days:
            flags.append((day.day, None))
            continue
        flags.append((day.day, _beyond(statistics.mean(recent), rules.concern, rules.threshold)))
    return flags


def _pattern_flag(
    day: date, pattern: PatternRules, index: dict[Metric, dict[date, ScoredDay]], rules: Rules
) -> bool | None:
    """True when every metric of the pattern deviates on this day; None if any has no score."""
    scores: list[float] = []
    for metric in pattern.metrics:
        point = index[metric].get(day)
        if point is None or point.z is None:
            return None
        scores.append(point.z)
    return all(
        _beyond(z, rules.metrics[metric].concern, pattern.threshold)
        for z, metric in zip(scores, pattern.metrics, strict=True)
    )


def find(person_id: str, scored: dict[Metric, list[ScoredDay]], rules: Rules) -> list[Finding]:
    """All findings for one person, in the order they were confirmed."""
    index = {metric: {d.day: d for d in days} for metric, days in scored.items()}
    found: list[Finding] = []
    for metric, days in scored.items():
        metric_rules = rules.metrics[metric]
        concern = metric_rules.concern
        side = "above" if concern == "high" else "below"
        description = f"{metric.label} {side} the usual range"
        if metric_rules.average_days > 1:
            description += f", averaged over {metric_rules.average_days} days,"
        flags = _metric_flags(days, metric_rules)
        for run in runs(flags, metric_rules.min_days, metric_rules.max_gap_days):
            found.append(
                _finding(
                    person_id,
                    "deviation",
                    (metric,),
                    concern,
                    run,
                    metric_rules.min_days,
                    index,
                    description,
                    lookback=metric_rules.average_days - 1,
                )
            )
    for pattern in rules.patterns:
        if not all(m in index for m in pattern.metrics):
            continue
        all_days = sorted(set().union(*(index[m].keys() for m in pattern.metrics)))
        pattern_flags = [(day, _pattern_flag(day, pattern, index, rules)) for day in all_days]
        for run in runs(pattern_flags, pattern.min_days, pattern.max_gap_days):
            found.append(
                _finding(
                    person_id,
                    pattern.kind,
                    pattern.metrics,
                    "pattern",
                    run,
                    pattern.min_days,
                    index,
                    pattern.description,
                )
            )
    return sorted(found, key=lambda f: (f.confirmed_on, f.id))


def analyse_person(person_id: str, metrics: dict[Metric, Series], rules: Rules) -> Analysis:
    scored = score_person(metrics, rules)
    return Analysis(person_id, scored, find(person_id, scored, rules))


def analyse(observations: Iterable[Observation], rules: Rules) -> list[Analysis]:
    """Baselines and findings for every person in the data."""
    return [
        analyse_person(person_id, metrics, rules)
        for person_id, metrics in group(observations).items()
    ]
