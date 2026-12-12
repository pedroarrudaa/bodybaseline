"""Detection eval: findings scored against the known truth of synthetic people.

Three methods run on the same people with the same rules (thresholds, persistence, patterns).
Only the reference for "usual" changes:

- personal: each person's own baseline, with artefact handling (the shipped rules);
- personal, no artefact handling: the same, without the device reset and travel washout;
- population: one reference for everyone, the pooled median and spread of the whole cohort.

A finding detects an expected scenario if it is relevant to it and is confirmed between the
scenario's start and its end plus a grace period. A finding confirmed outside every expected
scenario is a false alarm. False alarms are always reported next to detections.

A negative control scores the same findings against another person's scenarios. Detection should
then fall to what chance gives; if it did not, the scoring would reward something other than
finding the right change in the right person at the right time.
"""

from __future__ import annotations

import dataclasses
import math
import platform
import statistics
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from bodybaseline.baseline import (
    MAD_TO_SD,
    DayStatus,
    ScoredDay,
    from_scale,
    score_person,
    to_scale,
)
from bodybaseline.daily import Metric, Observation, Series, group
from bodybaseline.findings import Finding, find
from bodybaseline.rules import Rules
from bodybaseline.synth import ARTEFACTS, EXPECTED, Truth

GRACE_DAYS = 3
MONTH_DAYS = 30
# The negative control gives each person the truth of the person this many places after them,
# for each shift in turn, and pools the results.
CONTROL_SHIFTS = (1, 2, 3, 4, 5)

# Which findings count as detecting each expected scenario. A finding never names the cause, so
# training overload and illness onset are detected by the same recovery findings.
RELEVANT = {
    "sleep_debt": frozenset({"sleep_duration_low"}),
    "training_overload": frozenset({"resting_heart_rate_high", "hrv_rmssd_low", "recovery_strain"}),
    "illness_onset": frozenset(
        {"resting_heart_rate_high", "hrv_rmssd_low", "recovery_strain", "steps_low"}
    ),
}


@dataclass
class MethodResult:
    name: str
    description: str
    detected: dict[str, list[bool]] = field(default_factory=dict)
    delays: dict[str, list[int]] = field(default_factory=dict)
    traps: dict[str, list[bool]] = field(default_factory=dict)
    findings: int = 0
    false_alarms: int = 0
    monitored_days: int = 0
    control: dict[str, list[bool]] = field(default_factory=dict)

    @property
    def false_alarms_per_month(self) -> float:
        return self.false_alarms / (self.monitored_days / MONTH_DAYS)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "detection": {
                kind: {
                    "detected": sum(hits),
                    "total": len(hits),
                    "rate": _rate(hits),
                    "ci95": wilson(sum(hits), len(hits)),
                    "median_delay_days": _median(self.delays.get(kind, [])),
                }
                for kind, hits in self.detected.items()
            },
            "false_alarms": self.false_alarms,
            "monitored_days": self.monitored_days,
            "false_alarms_per_person_month": round(self.false_alarms_per_month, 3),
            "artefacts_with_a_finding": {
                kind: {"triggered": sum(hits), "total": len(hits)}
                for kind, hits in self.traps.items()
            },
            "findings": self.findings,
            "negative_control": {
                kind: {"detected": sum(hits), "total": len(hits), "rate": _rate(hits)}
                for kind, hits in self.control.items()
            },
        }


def _rate(hits: list[bool]) -> float | None:
    return round(sum(hits) / len(hits), 3) if hits else None


def _median(values: list[int]) -> float | None:
    return statistics.median(values) if values else None


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """95 % Wilson score interval for a proportion; sound for small samples."""
    if total == 0:
        return None
    p = successes / total
    denominator = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denominator
    return round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)


def _window(scenario_start: date, scenario_end: date) -> tuple[date, date]:
    return scenario_start, scenario_end + timedelta(GRACE_DAYS)


def _inside(day: date, window: tuple[date, date]) -> bool:
    return window[0] <= day <= window[1]


def score_findings(
    name: str,
    description: str,
    findings: dict[str, list[Finding]],
    truth: dict[str, Truth],
) -> MethodResult:
    """Count detections, delays, false alarms and triggered artefacts for one method."""
    result = MethodResult(name, description)
    result.detected = {kind: [] for kind in EXPECTED}
    result.delays = {kind: [] for kind in EXPECTED}
    result.traps = {kind: [] for kind in ARTEFACTS}
    for person_id, person in truth.items():
        found = findings.get(person_id, [])
        result.findings += len(found)
        expected = [s for s in person.scenarios if s.expected]
        windows = [_window(s.start, s.end) for s in expected]
        for scenario, window in zip(expected, windows, strict=True):
            if scenario.kind not in RELEVANT:
                continue  # a special scenario (a red flag): not part of detection
            hits = [
                f.confirmed_on
                for f in found
                if f.label in RELEVANT[scenario.kind] and _inside(f.confirmed_on, window)
            ]
            result.detected[scenario.kind].append(bool(hits))
            if hits:
                result.delays[scenario.kind].append((min(hits) - scenario.start).days)
        false = [f for f in found if not any(_inside(f.confirmed_on, w) for w in windows)]
        result.false_alarms += len(false)
        expected_days = sum((w[1] - w[0]).days + 1 for w in windows)
        result.monitored_days += person.days - expected_days
        for scenario in person.scenarios:
            if not scenario.expected:
                window = _window(scenario.start, scenario.end)
                result.traps[scenario.kind].append(
                    any(_inside(f.confirmed_on, window) for f in false)
                )
    return result


def population_reference(
    observations: Iterable[Observation], rules: Rules
) -> dict[Metric, tuple[float, float]]:
    """The pooled median and robust spread of every plausible value in the cohort, per metric,
    on each metric's scale: one reference for everyone."""
    pooled: dict[Metric, list[float]] = {m: [] for m in Metric}
    for obs in observations:
        if obs.plausible:
            pooled[obs.metric].append(to_scale(obs.value, rules.metrics[obs.metric].scale))
    reference = {}
    for metric, values in pooled.items():
        if not values:
            continue
        centre = statistics.median(values)
        mad = statistics.median(abs(v - centre) for v in values)
        spread = max(MAD_TO_SD * mad, rules.metrics[metric].spread_floor)
        reference[metric] = (centre, spread)
    return reference


def score_population(
    metrics: dict[Metric, Series], reference: dict[Metric, tuple[float, float]], rules: Rules
) -> dict[Metric, list[ScoredDay]]:
    """Score every day against the population reference. No warm-up, no artefact handling: the
    way a fixed cut-off for everyone behaves."""
    scored: dict[Metric, list[ScoredDay]] = {}
    for metric, series in metrics.items():
        scale = rules.metrics[metric].scale
        centre, spread = reference[metric]
        days = []
        for day in sorted(series):
            obs = series[day]
            if not obs.plausible:
                days.append(ScoredDay(day, metric, obs.value, DayStatus.IMPLAUSIBLE, scale))
                continue
            z = (to_scale(obs.value, scale) - centre) / spread
            usual = from_scale(centre, scale)
            days.append(
                ScoredDay(day, metric, obs.value, DayStatus.SCORED, scale, usual, spread, 0, z)
            )
        scored[metric] = days
    return scored


Method = tuple[str, str, Callable[[str, dict[Metric, Series]], list[Finding]]]


def methods(observations: list[Observation], rules: Rules) -> list[Method]:
    """The three methods compared, each as a function from one person's data to findings."""
    raw = dataclasses.replace(
        rules,
        baseline=dataclasses.replace(rules.baseline, device_reset=False, travel_washout_days=0),
    )
    reference = population_reference(observations, rules)
    return [
        (
            "personal",
            "own 28-day baseline, device reset and travel washout",
            lambda pid, m: find(pid, score_person(m, rules), rules),
        ),
        (
            "personal, no artefact handling",
            "own 28-day baseline, no device reset, no travel washout",
            lambda pid, m: find(pid, score_person(m, raw), raw),
        ),
        (
            "population",
            "one reference for everyone: the cohort's pooled median and spread",
            lambda pid, m: find(pid, score_population(m, reference, rules), rules),
        ),
    ]


def shifted_truth(truth: dict[str, Truth], shift: int) -> dict[str, Truth]:
    """Each person keeps their own period but gets the scenarios of the person `shift` places
    after them, in the order of their ids."""
    ids = sorted(truth)
    return {
        pid: dataclasses.replace(truth[pid], scenarios=truth[ids[(i + shift) % len(ids)]].scenarios)
        for i, pid in enumerate(ids)
    }


def negative_control(
    findings: dict[str, list[Finding]], truth: dict[str, Truth]
) -> dict[str, list[bool]]:
    """Detection of the same findings against other people's scenarios, pooled over the shifts.
    Empty with fewer people than the largest shift needs, where a shift would come back round."""
    pooled: dict[str, list[bool]] = {kind: [] for kind in EXPECTED}
    if len(truth) <= max(CONTROL_SHIFTS):
        return {}
    for shift in CONTROL_SHIFTS:
        scored = score_findings("control", "", findings, shifted_truth(truth, shift))
        for kind in EXPECTED:
            pooled[kind] += scored.detected[kind]
    return pooled


def run(
    observations: list[Observation], truth: dict[str, Truth], rules: Rules
) -> list[MethodResult]:
    grouped = group(observations)
    results = []
    for name, description, method in methods(observations, rules):
        findings = {pid: method(pid, metrics) for pid, metrics in grouped.items()}
        result = score_findings(name, description, findings, truth)
        result.control = negative_control(findings, truth)
        results.append(result)
    return results


def machine() -> str:
    """A one-line description of the machine, for the report."""
    cpu = platform.processor() or platform.machine()
    if sys.platform == "darwin":
        try:
            brand = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
            cpu = brand or cpu
        except OSError:
            pass
    return f"{cpu}, {platform.platform()}, Python {sys.version.split()[0]}"


def _pct(hits: list[bool]) -> str:
    if not hits:
        return "-"
    low, high = wilson(sum(hits), len(hits)) or (0.0, 0.0)
    return f"{sum(hits)}/{len(hits)} = {sum(hits) / len(hits):.0%} ({low:.0%}–{high:.0%})"


def markdown(results: list[MethodResult], context: dict[str, Any]) -> str:
    """The results as a Markdown report that states how they were produced."""
    lines = [
        "# Detection eval",
        "",
        f"- Date: {context['date']}",
        f"- Command: `{context['command']}`",
        f"- Data: {context['data']}",
        f"- Rules: {context['rules']}",
        f"- Machine: {context['machine']}",
        f"- Grace period after a scenario ends: {GRACE_DAYS} days",
        "",
        "Synthetic people only. The effect sizes are generator assumptions "
        "(docs/synthetic-people.md), so these numbers describe the code on this generator, "
        "not accuracy on real bodies.",
        "",
        "## Detection of expected scenarios",
        "",
        "Detected / total = rate (95 % Wilson interval); median delay in days from the "
        "scenario's start to the confirmation of the first relevant finding.",
        "",
        "| method | " + " | ".join(EXPECTED) + " | median delay (days) |",
        "|---|" + "---|" * (len(EXPECTED) + 1),
    ]
    for r in results:
        delays = [d for kind in EXPECTED for d in r.delays[kind]]
        delay = f"{statistics.median(delays):g}" if delays else "-"
        cells = " | ".join(_pct(r.detected[kind]) for kind in EXPECTED)
        lines.append(f"| {r.name} | {cells} | {delay} |")
    lines += [
        "",
        "## False alarms",
        "",
        "A false alarm is a finding confirmed outside every expected scenario. The rate is per "
        "person per 30 days of monitoring outside expected scenarios.",
        "",
        "| method | false alarms | per person-month | "
        + " | ".join(f"{k} with a finding" for k in ARTEFACTS)
        + " | all findings |",
        "|---|---|---|" + "---|" * (len(ARTEFACTS) + 1),
    ]
    for r in results:
        traps = " | ".join(f"{sum(r.traps[k])}/{len(r.traps[k])}" for k in ARTEFACTS)
        lines.append(
            f"| {r.name} | {r.false_alarms} | {r.false_alarms_per_month:.2f} | {traps} | "
            f"{r.findings} |"
        )
    if any(r.control for r in results):
        shifts = ", ".join(str(s) for s in CONTROL_SHIFTS)
        lines += [
            "",
            "## Negative control: another person's scenarios",
            "",
            "The same findings, scored against the scenarios of another person: each person in "
            f"turn gets those of the person {shifts} places after them, and the results are "
            "pooled. A finding then counts only where it falls by chance inside someone else's "
            "scenario, so detection should fall far below the table above.",
            "",
            "| method | " + " | ".join(EXPECTED) + " |",
            "|---|" + "---|" * len(EXPECTED),
        ]
        for r in results:
            cells = " | ".join(_pct(r.control.get(kind, [])) for kind in EXPECTED)
            lines.append(f"| {r.name} | {cells} |")
    lines += ["", "## Methods", ""]
    lines += [f"- **{r.name}**: {r.description}." for r in results]
    lines += [
        "",
        "All three use the same rules file: thresholds, persistence and patterns. Only the "
        'reference for "usual" changes.',
        "",
    ]
    return "\n".join(lines)
