from datetime import date, timedelta

import pytest

from bodybaseline import rules as rules_module
from bodybaseline.baseline import DayStatus, ScoredDay
from bodybaseline.daily import Metric
from bodybaseline.findings import analyse_person, find, runs
from bodybaseline.synth import generate_person

RULES = rules_module.load()
RHR, HRV = Metric.RESTING_HEART_RATE, Metric.HRV_RMSSD
D0 = date(2026, 3, 1)


def d(i):
    return D0 + timedelta(i)


def scored(metric, zs, usual=60.0, spread=2.0, scale="linear"):
    """Scored days from a list of z values; None gives a day without a score."""
    out = []
    for i, z in enumerate(zs):
        if z is None:
            out.append(ScoredDay(d(i), metric, usual, DayStatus.WARMING_UP, scale))
            continue
        value = usual * (1.05**z) if scale == "log" else usual + z * spread
        out.append(ScoredDay(d(i), metric, value, DayStatus.SCORED, scale, usual, spread, 20, z))
    return out


def test_runs_need_enough_days_in_a_row():
    flags = [(d(0), True), (d(1), True), (d(2), False), (d(3), True)]
    assert runs(flags, min_days=2, max_gap_days=1) == [[d(0), d(1)]]


def test_a_missing_day_does_not_break_a_run_but_a_normal_day_does():
    with_gap = [(d(0), True), (d(2), True), (d(3), True)]  # day 1 has no data
    assert runs(with_gap, 3, max_gap_days=1) == [[d(0), d(2), d(3)]]
    long_gap = [(d(0), True), (d(3), True), (d(4), True)]
    assert runs(long_gap, 3, max_gap_days=1) == []
    unscored = [(d(0), True), (d(1), None), (d(2), True), (d(3), True)]
    assert runs(unscored, 3, max_gap_days=1) == [[d(0), d(2), d(3)]]


def test_deviation_finding_carries_its_evidence():
    days = {RHR: scored(RHR, [0, 0.5, 2.5, 3.0, 2.2, 2.3, 0.1])}
    (finding,) = find("p1", days, RULES)
    assert finding.id == "resting_heart_rate_high@2026-03-03"
    assert (finding.start, finding.end, finding.confirmed_on) == (d(2), d(5), d(5))
    assert [e.day for e in finding.evidence] == [d(2), d(3), d(4), d(5)]
    assert finding.evidence[0].value == 65.0 and finding.evidence[0].usual == 60.0
    assert finding.strength == pytest.approx(2.5, abs=0.01)
    assert finding.summary == (
        "Resting heart rate above the usual range on 4 days between 2026-03-03 and "
        "2026-03-06: 65 bpm on average against a usual 60 bpm (5 bpm higher)."
    )


def test_averaged_rule_catches_an_accumulating_change():
    sleep = Metric.SLEEP_DURATION
    # No single night reaches the threshold on its own run, but the 7-day mean does.
    zs = [0, 0, 0, -1.4, -0.9, -1.6, -1.2, -1.5, -0.8, -1.7, -1.3, -1.6, 0.5]
    (finding,) = find("p1", {sleep: scored(sleep, zs, usual=420, spread=30)}, RULES)
    assert finding.label == "sleep_duration_low"
    assert "averaged over 7 days" in finding.summary
    assert finding.evidence[0].day <= d(4)  # the evidence includes the nights behind the average
    assert all(e.metric is sleep for e in finding.evidence)


def test_concern_direction_is_respected():
    days = {RHR: scored(RHR, [-3, -3, -3, -3])}  # a lower resting heart rate is not a concern
    assert find("p1", days, RULES) == []


def test_pattern_needs_both_metrics_on_the_same_days():
    rhr = scored(RHR, [0, 1.7, 1.8, 1.6, 0])  # below the single-metric threshold of 2
    hrv = scored(HRV, [0, -1.6, -1.9, -1.7, 0], usual=45, scale="log")
    findings = find("p1", {RHR: rhr, HRV: hrv}, RULES)
    assert [f.kind for f in findings] == ["recovery_strain"]
    (pattern,) = findings
    assert pattern.metrics == (RHR, HRV) and pattern.direction == "pattern"
    assert pattern.confirmed_on == d(2)  # two days in a row
    assert len(pattern.evidence) == 6
    assert pattern.summary.startswith(
        "Resting heart rate above and heart-rate variability below the usual range together "
        "on 3 days between 2026-03-02 and 2026-03-04: resting heart rate"
    )

    hrv_flat = scored(HRV, [0, 0, 0, 0, 0], usual=45, scale="log")
    assert find("p1", {RHR: rhr, HRV: hrv_flat}, RULES) == []


def test_no_finding_while_warming_up():
    days = {RHR: scored(RHR, [None, None, None, None])}
    assert find("p1", days, RULES) == []


def test_illness_onset_is_found_as_recovery_strain():
    person = generate_person("p001", seed=7, scenarios=["illness_onset"])
    (scenario,) = person.scenarios
    metrics = {}
    for o in person.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    analysis = analyse_person("p001", metrics, RULES)
    during = [f for f in analysis.findings if scenario.start <= f.confirmed_on <= scenario.end]
    assert any(f.kind == "recovery_strain" for f in during)
    assert all(f.evidence for f in analysis.findings)


def test_finding_serialises():
    days = {RHR: scored(RHR, [3, 3, 3, 3])}
    (finding,) = find("p1", days, RULES)
    data = finding.as_dict()
    assert data["metrics"] == ["resting_heart_rate"] and data["confirmed_on"] == "2026-03-04"
    assert data["evidence"][0] == {
        "day": "2026-03-01",
        "metric": "resting_heart_rate",
        "value": 66.0,
        "unit": "bpm",
        "usual": 60.0,
        "spreads": 3.0,
    }
