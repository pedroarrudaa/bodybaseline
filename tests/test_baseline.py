import dataclasses
from datetime import date, timedelta

import pytest

from bodybaseline import rules as rules_module
from bodybaseline.baseline import DayStatus, score
from bodybaseline.daily import Metric, Observation

RULES = rules_module.load()
RHR = Metric.RESTING_HEART_RATE
START = date(2026, 1, 1)


def series(values, metric=RHR, devices=None, zones=None):
    """day index -> value; None leaves the day missing."""
    out = {}
    for index, value in enumerate(values):
        if value is None:
            continue
        day = START + timedelta(index)
        out[day] = Observation(
            person_id="p1",
            day=day,
            metric=metric,
            value=value,
            source="test",
            device=(devices or {}).get(index, "watch-a"),
            timezone=(zones or {}).get(index, "Europe/Berlin"),
        )
    return out


STEADY = [60, 61, 59, 60, 62, 58, 60, 61, 59, 60, 61, 60, 59, 61, 60, 62, 58, 60]


def test_warms_up_then_scores():
    days = score(series(STEADY), RHR, RULES)
    assert [d.status for d in days[:14]] == [DayStatus.WARMING_UP] * 14
    assert days[14].status is DayStatus.SCORED and days[14].history == 14
    assert days[14].usual == 60
    assert days[14].z == pytest.approx(0.0)


def test_a_day_is_not_part_of_its_own_baseline():
    days = score(series([*STEADY[:16], 75]), RHR, RULES)
    assert days[16].usual == 60 and days[16].z > 5


def test_one_odd_day_barely_moves_the_baseline():
    days = score(series([*STEADY[:15], 90, 60, 60]), RHR, RULES)
    assert days[16].usual == 60
    assert days[17].usual == 60


def test_missing_days_are_skipped_not_zero():
    values = [*STEADY[:10], None, None, *STEADY[10:]]
    days = score(series(values), RHR, RULES)
    assert all(d.value > 0 for d in days)
    assert {d.day for d in days}.isdisjoint({START + timedelta(10), START + timedelta(11)})


def test_implausible_reading_is_marked_and_kept_out():
    values = [*STEADY[:15], 0, 61]
    days = score(series(values), RHR, RULES)
    assert days[15].status is DayStatus.IMPLAUSIBLE and days[15].z is None
    assert days[16].history == 15  # the 0 did not enter the history


def test_device_change_starts_a_new_baseline():
    values = STEADY + [57] * 16
    devices = {i: "ring-b" for i in range(len(STEADY), len(values))}
    days = score(series(values, devices=devices), RHR, RULES)
    first_new = days[len(STEADY)]
    assert first_new.status is DayStatus.WARMING_UP and first_new.history == 0
    assert days[-1].status is DayStatus.SCORED and days[-1].usual == 57


def test_without_device_reset_the_offset_looks_like_a_change():
    values = STEADY + [55] * 4
    devices = {i: "ring-b" for i in range(len(STEADY), len(values))}
    rules = dataclasses.replace(
        RULES, baseline=dataclasses.replace(RULES.baseline, device_reset=False)
    )
    days = score(series(values, devices=devices), RHR, rules)
    assert days[-1].status is DayStatus.SCORED and days[-1].z < -2


def test_time_zone_change_starts_a_washout():
    values = STEADY + [70, 68, 66, 61, 60]
    far = len(STEADY)
    zones = {i: "America/New_York" for i in range(far, len(values))}
    days = score(series(values, zones=zones), RHR, RULES)
    assert [d.status for d in days[far : far + 3]] == [DayStatus.TIME_ZONE_CHANGE] * 3
    assert days[far + 3].status is DayStatus.SCORED
    assert days[far + 3].history == len(STEADY) - 0  # washout days did not feed the baseline


def test_window_forgets_old_days():
    values = [50] * 20 + [65] * 30
    days = score(series(values), RHR, RULES)
    assert days[-1].usual == 65


def test_log_scale_band_is_proportional():
    hrv = [40, 42, 38, 41, 39, 40, 43, 37, 40, 41, 39, 40, 42, 38, 40]
    days = score(series(hrv, metric=Metric.HRV_RMSSD), Metric.HRV_RMSSD, RULES)
    last = days[-1]
    low, high = last.band(2)
    assert last.scale == "log" and last.usual == pytest.approx(40)
    assert low * high == pytest.approx(last.usual**2)  # symmetric on a log scale


def test_spread_floor_keeps_a_steady_person_from_alarming():
    days = score(series([60] * 15 + [61]), RHR, RULES)
    assert days[-1].spread == RULES.metrics[RHR].spread_floor
    assert days[-1].z == pytest.approx(1.0)


def test_default_rules_cover_every_metric():
    assert set(RULES.metrics) == set(Metric)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("version = 1\n[metrics]\n", "missing"),
        ("version = 1\ntypo = 2\n", "unknown keys: typo"),
        ("version = 1\n[baseline]\nwindow_days = 7\nmin_history_days = 14\n", "between 1"),
    ],
)
def test_rules_errors(tmp_path, text, message):
    path = tmp_path / "rules.toml"
    path.write_text(text)
    with pytest.raises(rules_module.RulesError, match=message):
        rules_module.load(path)


def test_rules_error_names_the_key(tmp_path):
    text = (rules_module.resources.files("bodybaseline.rules") / "default.toml").read_text()
    path = tmp_path / "rules.toml"
    path.write_text(text.replace('scale = "log"', 'scale = "cubic"', 1))
    with pytest.raises(rules_module.RulesError, match=r"metrics.hrv_rmssd.scale"):
        rules_module.load(path)
