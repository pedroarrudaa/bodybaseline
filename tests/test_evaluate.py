import json
from datetime import date, timedelta

import pytest

from bodybaseline import rules as rules_module
from bodybaseline.cli import main
from bodybaseline.daily import Metric
from bodybaseline.evaluate import (
    CONTROL_SHIFTS,
    negative_control,
    population_reference,
    run,
    score_findings,
    score_population,
    shifted_truth,
    wilson,
)
from bodybaseline.findings import Finding
from bodybaseline.synth import Scenario, Truth, generate_cohort

RULES = rules_module.load()
D0 = date(2026, 1, 5)


def day(i):
    return D0 + timedelta(i)


def finding(label, confirmed):
    return Finding(
        id=f"{label}@{day(confirmed - 1)}",
        person_id="p1",
        kind="deviation",
        metrics=(Metric.RESTING_HEART_RATE,),
        direction="high",
        start=day(confirmed - 1),
        end=day(confirmed),
        confirmed_on=day(confirmed),
        days=2,
        strength=2.5,
        evidence=(),
        summary="",
    )


def test_wilson_interval():
    assert wilson(0, 10) == (0.0, 0.278)
    assert wilson(10, 10) == (0.722, 1.0)
    assert wilson(0, 0) is None


def test_detection_delay_false_alarms_and_traps():
    truth = {
        "p1": Truth(
            start=D0,
            days=120,
            scenarios=(
                Scenario("illness_onset", day(50), day(55), True),
                Scenario("travel", day(80), day(90), False),
            ),
        )
    }
    found = {
        "p1": [
            finding("sleep_duration_low", 51),  # not relevant to illness, but not false
            finding("recovery_strain", 53),  # detects the illness, 3 days after it started
            finding("steps_low", 85),  # false, during travel
            finding("resting_heart_rate_high", 110),  # false
        ]
    }
    result = score_findings("m", "", found, truth)
    assert result.detected["illness_onset"] == [True]
    assert result.delays["illness_onset"] == [3]
    assert result.false_alarms == 2
    assert result.traps["travel"] == [True]
    assert result.monitored_days == 120 - (6 + 3)
    assert result.false_alarms_per_month == pytest.approx(2 / (111 / 30))


def test_a_finding_after_the_grace_period_does_not_count():
    truth = {"p1": Truth(D0, 120, (Scenario("sleep_debt", day(50), day(60), True),))}
    late = {"p1": [finding("sleep_duration_low", 64)]}
    result = score_findings("m", "", late, truth)
    assert result.detected["sleep_debt"] == [False] and result.false_alarms == 1


def test_population_reference_scores_the_cohort_median_as_zero():
    people = generate_cohort(5, seed=3, days=60)
    observations = [o for p in people for o in p.observations]
    reference = population_reference(observations, RULES)
    centre, _ = reference[Metric.RESTING_HEART_RATE]
    series = {o.day: o for o in people[0].observations if o.metric is Metric.RESTING_HEART_RATE}
    scored = score_population({Metric.RESTING_HEART_RATE: series}, reference, RULES)
    first = next(d for d in scored[Metric.RESTING_HEART_RATE] if d.z is not None)
    assert first.z == pytest.approx((first.value - centre) / first.spread)
    assert first.history == 0  # no personal history behind a population score


def test_run_compares_three_methods():
    people = generate_cohort(6, seed=4, days=150)
    observations = [o for p in people for o in p.observations]
    truth = {p.person_id: Truth(p.start, p.days, tuple(p.scenarios)) for p in people}
    results = run(observations, truth, RULES)
    assert [r.name for r in results] == [
        "personal",
        "personal, no artefact handling",
        "population",
    ]
    assert all(r.monitored_days > 0 for r in results)


def own_illness(people: int) -> tuple[dict[str, Truth], dict[str, list[Finding]]]:
    """People with an illness each in their own weeks, and a finding that detects each one."""
    truth, found = {}, {}
    for i in range(people):
        start = 10 + 15 * i
        illness = Scenario("illness_onset", day(start), day(start + 4), True)
        truth[f"p{i}"] = Truth(D0, 120, (illness,))
        found[f"p{i}"] = [finding("recovery_strain", start + 2)]
    return truth, found


def test_shifted_truth_gives_each_person_someone_elses_scenarios():
    truth, _ = own_illness(7)
    shifted = shifted_truth(truth, 2)
    assert shifted.keys() == truth.keys()
    assert shifted["p0"].scenarios == truth["p2"].scenarios
    assert shifted["p6"].scenarios == truth["p1"].scenarios  # comes back round
    assert all(shifted[p].start == truth[p].start for p in truth)
    # a reordering: every person's scenarios are given to exactly one person
    assert sorted(repr(s.scenarios) for s in shifted.values()) == sorted(
        repr(t.scenarios) for t in truth.values()
    )


def test_the_negative_control_finds_nothing_where_nothing_was_hidden():
    truth, found = own_illness(7)
    assert score_findings("m", "", found, truth).detected["illness_onset"] == [True] * 7
    control = negative_control(found, truth)
    assert len(control["illness_onset"]) == 7 * len(CONTROL_SHIFTS)
    assert not any(control["illness_onset"])


def test_the_negative_control_needs_more_people_than_the_largest_shift():
    truth, found = own_illness(max(CONTROL_SHIFTS))
    assert negative_control(found, truth) == {}


def test_the_report_shows_the_negative_control(tmp_path, capsys):
    cohort = tmp_path / "cohort"
    main(["synth", "--people", "8", "--days", "120", "--seed", "2", "--out", str(cohort)])
    report, results = tmp_path / "r.md", tmp_path / "r.json"
    assert main(["eval", str(cohort), "--out", str(report), "--json", str(results)]) == 0
    assert "## Negative control: another person's scenarios" in report.read_text()
    (personal, *_) = json.loads(results.read_text())["results"]
    control = personal["negative_control"]
    assert set(control) == {"sleep_debt", "training_overload", "illness_onset"}
    totals = {kind: v["total"] for kind, v in personal["detection"].items()}
    assert sum(v["total"] for v in control.values()) == len(CONTROL_SHIFTS) * sum(totals.values())


def test_eval_command_writes_a_report(tmp_path, capsys):
    cohort = tmp_path / "cohort"
    main(["synth", "--people", "4", "--days", "120", "--seed", "2", "--out", str(cohort)])
    report, results = tmp_path / "r.md", tmp_path / "r.json"
    assert main(["eval", str(cohort), "--out", str(report), "--json", str(results)]) == 0
    text = report.read_text()
    assert "# Detection eval" in text and "seed 2" in text and "version 2" in text
    assert f"bodybaseline eval {cohort}" in text
    assert "per person-month" in text
    assert '"false_alarms_per_person_month"' in results.read_text()
