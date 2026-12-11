import json
from datetime import date

import pytest

from bodybaseline.daily import (
    FIELDS,
    SCHEMA,
    DataError,
    Metric,
    Observation,
    group,
    read,
    read_csv,
    read_json,
    write,
)


def obs(day: int, metric: Metric = Metric.RESTING_HEART_RATE, value: float = 58.0, **kw):
    fields = {"person_id": "p1", "source": "synthetic", "device": "watch-a", "timezone": "UTC"}
    fields.update(kw)
    return Observation(day=date(2026, 1, day), metric=metric, value=value, **fields)


def write_rows(path, rows, header=FIELDS):
    lines = [",".join(header)] + [",".join(row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize("suffix", [".csv", ".json"])
def test_round_trip(tmp_path, suffix):
    data = [
        obs(1),
        obs(2, Metric.HRV_RMSSD, 47.25),
        obs(3, Metric.SLEEP_DURATION, 431.5, timezone="Europe/Berlin"),
        obs(3, Metric.STEPS, 8123, person_id="p2", device="ring-b"),
    ]
    path = tmp_path / f"daily{suffix}"
    write(data, path)
    assert read(path) == sorted(data, key=lambda o: (o.person_id, o.day, o.metric.value))


def test_missing_day_stays_missing(tmp_path):
    path = tmp_path / "daily.csv"
    write_rows(
        path,
        [
            ["p1", "2026-01-01", "steps", "7000", "count", "synthetic", "w", "UTC"],
            ["p1", "2026-01-02", "steps", "", "count", "synthetic", "w", "UTC"],
            ["p1", "2026-01-03", "steps", "0", "count", "synthetic", "w", "UTC"],
        ],
    )
    days = {o.day.day: o.value for o in read_csv(path)}
    assert days == {1: 7000.0, 3: 0.0}  # the empty day is absent, a measured zero is kept

    write(read_csv(path), tmp_path / "out.csv")
    assert "2026-01-02" not in (tmp_path / "out.csv").read_text()


def test_json_null_value_is_missing(tmp_path):
    path = tmp_path / "daily.json"
    record = obs(1).as_dict()
    gap = {**record, "day": "2026-01-02", "value": None}
    path.write_text(json.dumps({"schema": SCHEMA, "observations": [record, gap]}))
    assert [o.day.day for o in read_json(path)] == [1]


def test_wrong_unit_names_the_line(tmp_path):
    path = tmp_path / "daily.csv"
    write_rows(
        path,
        [
            ["p1", "2026-01-01", "sleep_duration", "430", "min", "s", "w", "UTC"],
            ["p1", "2026-01-02", "sleep_duration", "7.2", "h", "s", "w", "UTC"],
        ],
    )
    with pytest.raises(DataError, match=r"daily.csv:3: the unit of sleep_duration must be 'min'"):
        read_csv(path)


def test_duplicate_day_is_rejected(tmp_path):
    with pytest.raises(
        DataError, match="observation 1: same person, day and metric as .*observation 0"
    ):
        write([obs(1), obs(1, value=60)], tmp_path / "x.csv")
    path = tmp_path / "daily.csv"
    row = ["p1", "2026-01-01", "steps", "1", "count", "s", "w", "UTC"]
    write_rows(path, [row, row])
    with pytest.raises(
        DataError, match=r"daily.csv:3: same person, day and metric as .*daily.csv:2"
    ):
        read_csv(path)


def test_missing_column(tmp_path):
    path = tmp_path / "daily.csv"
    write_rows(path, [["p1", "2026-01-01", "steps", "1", "count", "s", "w"]], FIELDS[:-1])
    with pytest.raises(DataError, match="missing columns: timezone"):
        read_csv(path)


def test_wrong_json_schema(tmp_path):
    path = tmp_path / "daily.json"
    path.write_text(json.dumps({"observations": []}))
    with pytest.raises(DataError, match="schema"):
        read_json(path)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"metric": "blood_pressure"}, "unknown metric"),
        ({"value": float("nan")}, "finite"),
        ({"value": -1}, "finite"),
        ({"timezone": "Mars/Base"}, "unknown time zone"),
        ({"timezone": "UTC+25:00"}, "unknown time zone"),
        ({"timezone": "+02:00"}, "unknown time zone"),
        ({"device": ""}, "device is empty"),
    ],
)
def test_invalid_observation(change, message):
    fields = {"day": 1, "metric": Metric.STEPS, "value": 1.0} | change
    day = date(2026, 1, fields.pop("day"))
    with pytest.raises(ValueError, match=message):
        Observation(
            person_id="p1",
            day=day,
            source="s",
            device=fields.pop("device", "w"),
            timezone=fields.pop("timezone", "UTC"),
            **fields,
        )


@pytest.mark.parametrize("zone", ["UTC+02:00", "UTC-05:30", "UTC+14:00", "Europe/Berlin"])
def test_a_fixed_offset_is_a_time_zone(zone):
    assert obs(1, timezone=zone).timezone == zone


def test_plausible():
    assert obs(1, value=58).plausible
    assert not obs(1, value=0).plausible  # an off-wrist reading, not a heart rate
    assert obs(1, Metric.STEPS, 0).plausible


def test_unknown_suffix(tmp_path):
    with pytest.raises(DataError, match=r"\.csv or \.json"):
        read(tmp_path / "data.parquet")


def test_group_orders_days():
    data = [obs(3), obs(1), obs(2, Metric.STEPS, 10), obs(1, person_id="p2")]
    grouped = group(data)
    assert list(grouped["p1"][Metric.RESTING_HEART_RATE]) == [date(2026, 1, 1), date(2026, 1, 3)]
    assert set(grouped) == {"p1", "p2"}
