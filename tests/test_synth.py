import json
import statistics
from datetime import timedelta

import pytest

from bodybaseline.daily import Metric, read
from bodybaseline.synth import (
    CENTRE,
    GAP_BETWEEN,
    KINDS,
    WARMUP_DAYS,
    generate_cohort,
    generate_person,
    read_truth,
    write_cohort,
)


def values(person, metric, first, last):
    return [
        o.value
        for o in person.observations
        if o.metric is metric and first <= o.day <= last and o.plausible
    ]


def before(person, scenario, metric, days=21):
    return values(person, metric, scenario.start - timedelta(days), scenario.start - timedelta(1))


def during(person, scenario, metric):
    return values(person, metric, scenario.start + timedelta(1), scenario.end)


def test_same_seed_same_people():
    a = generate_person("p001", seed=3)
    b = generate_person("p001", seed=3)
    c = generate_person("p001", seed=4)
    assert a.observations == b.observations and a.truth() == b.truth()
    assert a.observations != c.observations


def test_scenarios_wait_for_the_baseline_and_never_overlap():
    for person in generate_cohort(40, seed=1):
        for scenario in person.scenarios:
            assert (scenario.start - person.start).days >= WARMUP_DAYS
        for first, second in zip(person.scenarios, person.scenarios[1:], strict=False):
            assert second.start > first.end + timedelta(GAP_BETWEEN)


def test_every_kind_is_drawn():
    kinds = {s.kind for p in generate_cohort(60, seed=2) for s in p.scenarios}
    assert kinds == set(KINDS)


def test_illness_onset_raises_resting_heart_rate_and_lowers_hrv():
    person = generate_person("p001", seed=5, scenarios=["illness_onset"])
    (scenario,) = person.scenarios
    assert scenario.expected
    rhr = Metric.RESTING_HEART_RATE
    assert (
        statistics.mean(during(person, scenario, rhr))
        > statistics.mean(before(person, scenario, rhr)) + 3
    )
    hrv = Metric.HRV_RMSSD
    assert statistics.mean(during(person, scenario, hrv)) < 0.85 * statistics.mean(
        before(person, scenario, hrv)
    )


def test_sleep_debt_shortens_sleep():
    person = generate_person("p002", seed=5, scenarios=["sleep_debt"])
    (scenario,) = person.scenarios
    sleep = Metric.SLEEP_DURATION
    drop = statistics.mean(before(person, scenario, sleep)) - statistics.mean(
        during(person, scenario, sleep)
    )
    assert drop > 40


def test_data_gap_leaves_no_rows():
    person = generate_person("p003", seed=5, scenarios=["data_gap"])
    (scenario,) = person.scenarios
    assert not scenario.expected
    assert not [o for o in person.observations if scenario.covers(o.day)]


def test_travel_changes_time_zone_and_comes_back():
    person = generate_person("p004", seed=5, scenarios=["travel"])
    (scenario,) = person.scenarios
    zones = {o.day: o.timezone for o in person.observations}
    away = scenario.details["timezone"]
    assert zones.get(scenario.start + timedelta(1)) == away
    assert zones.get(scenario.end + timedelta(1)) == person.profile.timezone
    assert away != person.profile.timezone


def test_device_swap_is_permanent():
    person = generate_person("p005", seed=5, scenarios=["device_swap"])
    (scenario,) = person.scenarios
    devices = {o.day: o.device for o in person.observations}
    later = [d for day, d in devices.items() if day >= scenario.start]
    earlier = [d for day, d in devices.items() if day < scenario.start]
    assert set(later) == {scenario.details["device_to"]}
    assert set(earlier) == {scenario.details["device_from"]}


def test_missing_nights_are_missing_not_zero():
    person = generate_person("p006", seed=5, scenarios=[])
    sleep_days = {o.day for o in person.observations if o.metric is Metric.SLEEP_DURATION}
    assert 0 < person.days - len(sleep_days) < person.days * 0.2
    assert all(o.value > 0 for o in person.observations if o.metric is Metric.SLEEP_DURATION)


def test_unknown_kind():
    with pytest.raises(ValueError, match="unknown scenario kind"):
        generate_person("p001", seed=1, scenarios=["broken_leg"])


def test_cohort_files_round_trip(tmp_path):
    people = generate_cohort(5, seed=9, days=90)
    data_path, truth_path = write_cohort(people, tmp_path, seed=9)
    assert len(read(data_path)) == sum(len(p.observations) for p in people)
    truth = read_truth(truth_path)
    assert {k: list(v.scenarios) for k, v in truth.items()} == {
        p.person_id: p.scenarios for p in people
    }
    assert truth["p001"].days == 90 and truth["p001"].start == people[0].start


def test_same_levels_changes_the_usual_levels_and_nothing_else():
    drawn = generate_cohort(6, seed=7, days=120)
    same = generate_cohort(6, seed=7, days=120, same_levels=True)
    assert {tuple(p.profile.levels.values()) for p in same} == {tuple(CENTRE.values())}
    for a, b in zip(drawn, same, strict=True):
        assert a.scenarios == b.scenarios
        assert (a.profile.noise, a.profile.weekend, a.profile.drift) == (
            b.profile.noise,
            b.profile.weekend,
            b.profile.drift,
        )
        assert [(o.day, o.metric, o.device) for o in a.observations] == [
            (o.day, o.metric, o.device) for o in b.observations
        ]


def test_the_truth_file_says_when_levels_are_the_same(tmp_path):
    people = generate_cohort(2, seed=7, days=60)
    _, truth = write_cohort(people, tmp_path / "drawn", seed=7)
    assert "same_levels" not in json.loads(truth.read_text())["generator"]
    _, truth = write_cohort(people, tmp_path / "same", seed=7, same_levels=True)
    assert json.loads(truth.read_text())["generator"]["same_levels"] is True
