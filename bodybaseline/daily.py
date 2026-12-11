"""Daily metrics: one record per person, day and metric, read from and written to CSV or JSON.

A day with no measurement has no record. It is never filled with a zero, because a zero would
read as a real night without sleep or a real day without a single step.
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA = "bodybaseline.daily/1"
FIELDS = ("person_id", "day", "metric", "value", "unit", "source", "device", "timezone")


class Metric(StrEnum):
    SLEEP_DURATION = "sleep_duration"
    RESTING_HEART_RATE = "resting_heart_rate"
    HRV_RMSSD = "hrv_rmssd"
    STEPS = "steps"

    @property
    def unit(self) -> str:
        return UNITS[self]

    @property
    def label(self) -> str:
        return LABELS[self]


UNITS = {
    Metric.SLEEP_DURATION: "min",
    Metric.RESTING_HEART_RATE: "bpm",
    Metric.HRV_RMSSD: "ms",
    Metric.STEPS: "count",
}

LABELS = {
    Metric.SLEEP_DURATION: "sleep duration",
    Metric.RESTING_HEART_RATE: "resting heart rate",
    Metric.HRV_RMSSD: "heart-rate variability",
    Metric.STEPS: "steps",
}

DEFINITIONS = {
    Metric.SLEEP_DURATION: "minutes asleep in the main sleep that ended on this day",
    Metric.RESTING_HEART_RATE: "resting heart rate in beats per minute",
    Metric.HRV_RMSSD: "heart-rate variability as RMSSD in milliseconds, averaged over the night",
    Metric.STEPS: "steps in the local calendar day",
}

# Readings outside these ranges are not physiology but a device error (an off-wrist heart rate
# of 0, a pedometer overflow). They are kept in the data and left out of baselines.
PLAUSIBLE = {
    Metric.SLEEP_DURATION: (0.0, 1440.0),
    Metric.RESTING_HEART_RATE: (25.0, 220.0),
    Metric.HRV_RMSSD: (1.0, 400.0),
    Metric.STEPS: (0.0, 150_000.0),
}


class DataError(ValueError):
    """Data that cannot be read. The message names the file and the line or record, and what was
    expected there, but never repeats what the file holds: an error message ends up in logs and
    bug reports, and the cell could be a health value."""


@dataclass(frozen=True, slots=True)
class Observation:
    """One measured value for one person, local calendar day and metric."""

    person_id: str
    day: date
    metric: Metric
    value: float
    source: str
    device: str
    timezone: str

    def __post_init__(self) -> None:
        for name in ("person_id", "source", "device", "timezone"):
            if not getattr(self, name):
                raise ValueError(f"{name} is empty")
        if not isinstance(self.day, date):
            raise ValueError("day must be a date")
        if not isinstance(self.metric, Metric):
            object.__setattr__(self, "metric", _metric(self.metric))
        try:
            value = float(self.value)
        except (TypeError, ValueError):
            raise ValueError("value is not a number") from None
        if not math.isfinite(value) or value < 0:
            raise ValueError("value must be a finite number of zero or more")
        object.__setattr__(self, "value", value)
        _check_timezone(self.timezone)

    @property
    def plausible(self) -> bool:
        low, high = PLAUSIBLE[self.metric]
        return low <= self.value <= high

    def as_dict(self) -> dict[str, Any]:
        return {
            "person_id": self.person_id,
            "day": self.day.isoformat(),
            "metric": self.metric.value,
            "value": self.value,
            "unit": self.metric.unit,
            "source": self.source,
            "device": self.device,
            "timezone": self.timezone,
        }


def _metric(name: object) -> Metric:
    try:
        return Metric(str(name))
    except ValueError:
        known = ", ".join(m.value for m in Metric)
        raise ValueError(f"unknown metric; known metrics: {known}") from None


FIXED_OFFSET = re.compile(r"UTC[+-](?:0\d|1[0-4]):[0-5]\d")


@cache
def _check_timezone(name: str) -> None:
    """An IANA name, or a fixed offset such as UTC+02:00 when a source gives only the offset.
    Baselines only compare time zones from one day to the next, so either form works."""
    if FIXED_OFFSET.fullmatch(name):
        return
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        message = (
            "unknown time zone; use an IANA name such as Europe/Berlin, "
            "or a fixed offset such as UTC+02:00"
        )
        raise ValueError(message) from None


def _field(record: Mapping[str, Any], name: str) -> str:
    if name not in record:
        raise ValueError(f"no {name}")
    return str(record[name]).strip()


def from_record(record: Mapping[str, Any], where: str) -> Observation:
    """One observation from a CSV row or a JSON record; `where` names it in an error."""
    try:
        metric = _metric(_field(record, "metric"))
        if _field(record, "unit") != metric.unit:
            raise ValueError(f"the unit of {metric.value} must be {metric.unit!r}")
        try:
            day = date.fromisoformat(_field(record, "day"))
        except ValueError:
            raise ValueError("day must be a date such as 2026-03-01") from None
        return Observation(
            person_id=_field(record, "person_id"),
            day=day,
            metric=metric,
            value=record["value"],
            source=_field(record, "source"),
            device=_field(record, "device"),
            timezone=_field(record, "timezone"),
        )
    except (TypeError, ValueError) as exc:
        raise DataError(f"{where}: {exc}") from None


def _checked(rows: list[tuple[str, Observation]]) -> list[Observation]:
    """The observations in order, once it is sure that no two share person, day and metric.
    Each row comes with where it is, so that a duplicate is named by place, not by content."""
    seen: dict[tuple[str, date, Metric], str] = {}
    for where, obs in rows:
        key = (obs.person_id, obs.day, obs.metric)
        if key in seen:
            raise DataError(f"{where}: same person, day and metric as {seen[key]}")
        seen[key] = where
    return sorted((obs for _, obs in rows), key=lambda o: (o.person_id, o.day, o.metric.value))


def _numbered(
    observations: Iterable[Observation], path: str | Path
) -> list[tuple[str, Observation]]:
    return [(f"{path}: observation {index}", obs) for index, obs in enumerate(observations)]


def _missing(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read_csv(path: str | Path) -> list[Observation]:
    """Read a CSV with the columns in FIELDS. A row with an empty value is a missing day."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        absent = [name for name in FIELDS if name not in (reader.fieldnames or ())]
        if absent:
            raise DataError(f"{path}: missing columns: {', '.join(absent)}")
        rows = [
            (f"{path}:{line}", from_record(row, f"{path}:{line}"))
            for line, row in enumerate(reader, start=2)
            if not _missing(row["value"])
        ]
    return _checked(rows)


def read_json(path: str | Path) -> list[Observation]:
    """Read {"schema": SCHEMA, "observations": [...]}. A null value is a missing day."""
    path = Path(path)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DataError(f"{path}: not valid JSON: {exc}") from None
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise DataError(f"{path}: expected an object with schema {SCHEMA!r}")
    records = document.get("observations")
    if not isinstance(records, list):
        raise DataError(f"{path}: 'observations' must be a list")
    rows = []
    for index, record in enumerate(records):
        where = f"{path}: observation {index}"
        if not isinstance(record, dict):
            raise DataError(f"{where}: must be an object")
        if not _missing(record.get("value")):
            rows.append((where, from_record(record, where)))
    return _checked(rows)


def _format(value: float) -> str:
    rounded = round(value, 3)
    return str(int(rounded)) if rounded.is_integer() else repr(rounded)


def csv_row(obs: Observation) -> list[str]:
    """One observation as a CSV row in the order of FIELDS, its value rounded as files keep it."""
    record = obs.as_dict()
    record["value"] = _format(obs.value)
    return [record[name] for name in FIELDS]


def write_csv(observations: Iterable[Observation], path: str | Path) -> None:
    rows = _checked(_numbered(observations, path))
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(FIELDS)
        writer.writerows(csv_row(obs) for obs in rows)


def write_json(observations: Iterable[Observation], path: str | Path) -> None:
    rows = _checked(_numbered(observations, path))
    document = {"schema": SCHEMA, "observations": [obs.as_dict() for obs in rows]}
    Path(path).write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")


def read(path: str | Path) -> list[Observation]:
    """Read a .csv or .json file of daily metrics."""
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return read_csv(path)
    if suffix == ".json":
        return read_json(path)
    raise DataError(f"{path}: expected a .csv or .json file")


def write(observations: Iterable[Observation], path: str | Path) -> None:
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        write_csv(observations, path)
    elif suffix == ".json":
        write_json(observations, path)
    else:
        raise DataError(f"{path}: expected a .csv or .json file")


Series = dict[date, Observation]


def group(observations: Iterable[Observation]) -> dict[str, dict[Metric, Series]]:
    """person -> metric -> day -> observation, with days in calendar order."""
    grouped: dict[str, dict[Metric, Series]] = defaultdict(dict)
    for obs in sorted(observations, key=lambda o: (o.person_id, o.metric.value, o.day)):
        grouped[obs.person_id].setdefault(obs.metric, {})[obs.day] = obs
    return dict(grouped)
