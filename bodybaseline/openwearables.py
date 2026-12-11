"""Read daily metrics from a self-hosted Open Wearables API.

Open Wearables (https://github.com/the-momentum/open-wearables) collects data from many devices
and apps into one API. This adapter reads three of its daily summaries and turns them into
observations:

- `GET /api/v1/users/{user_id}/summaries/recovery`: `sleep_duration_seconds`,
  `resting_heart_rate_bpm` and `avg_hrv_rmssd_ms`.
- `GET /api/v1/users/{user_id}/summaries/activity`: `steps`.
- `GET /api/v1/users/{user_id}/summaries/sleep`: `zone_offset` of the main sleep, for the time
  zone of each day.

Written against Open Wearables at commit 97ecd5a (December 2026). Only counts are reported, never
values, so a run can be shared without sharing anyone's health data.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from bodybaseline.daily import Metric, Observation

API = "/api/v1"
KEY_HEADER = "X-Open-Wearables-API-Key"
KEY_VARIABLE = "OPEN_WEARABLES_API_KEY"
USERS_SCHEMA = "bodybaseline.users/1"  # which Open Wearables user is which person
PAGE_SIZE = 1000  # the largest page the API allows
OFFSET = re.compile(r"([+-])(\d{2}):?(\d{2})")

# A GET: (url, headers) -> (HTTP status, body).
Transport = Callable[[str, dict[str, str]], tuple[int, bytes]]


class OpenWearablesError(RuntimeError):
    """The API could not be read. The message never contains the API key, nor anything the API
    sent back."""


HINTS = {
    401: f"; the API key was refused, check {KEY_VARIABLE}",
    403: f"; the API key was refused, check {KEY_VARIABLE}",
    404: "; check the URL and the user id",
}


def urllib_transport(timeout_s: float = 30.0) -> Transport:
    def get(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise OpenWearablesError(f"cannot reach {url.split('?')[0]}: {reason}") from None

    return get


class Client:
    def __init__(self, base_url: str, api_key: str, transport: Transport | None = None):
        if not api_key:
            raise OpenWearablesError(f"no API key: set {KEY_VARIABLE}")
        self.base_url = base_url.rstrip("/")
        self._headers = {KEY_HEADER: api_key, "Accept": "application/json"}
        self._get = transport or urllib_transport()

    def pages(self, path: str, params: dict[str, str]) -> Iterator[dict[str, Any]]:
        """Every row of a paginated endpoint, following `next_cursor` until `has_more` is false."""
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            query = {**params, "limit": str(PAGE_SIZE), **({"cursor": cursor} if cursor else {})}
            url = f"{self.base_url}{API}{path}?{urllib.parse.urlencode(query)}"
            status, body = self._get(url, self._headers)
            if status != 200:
                # The body of an error is left out: it is the server's text, not ours, and
                # nothing promises that it never repeats a value.
                raise OpenWearablesError(f"GET {API}{path}: HTTP {status}{HINTS.get(status, '')}")
            try:
                document = json.loads(body)
                rows, pagination = document["data"], document.get("pagination") or {}
            except (ValueError, KeyError, TypeError):
                raise OpenWearablesError(f"GET {API}{path}: unexpected response") from None
            yield from rows
            cursor = pagination.get("next_cursor")
            if not pagination.get("has_more") or not cursor:
                return
            if cursor in seen:
                raise OpenWearablesError(f"GET {API}{path}: the same cursor came back twice")
            seen.add(cursor)


@dataclass
class Fetched:
    """The observations read, counts of what was left out and why, and of the observations
    whose row named no device."""

    observations: list[Observation]
    rows: Counter[str] = field(default_factory=Counter)
    skipped: Counter[str] = field(default_factory=Counter)
    unnamed_device: Counter[str] = field(default_factory=Counter)


def zone(offset: str) -> str:
    """`+02:00` (as Open Wearables gives it) to `UTC+02:00`."""
    if offset in ("Z", "z"):
        return "UTC+00:00"
    match = OFFSET.fullmatch(offset.strip())
    if match is None:
        raise OpenWearablesError("a zone_offset is not of the form +02:00")
    sign, hours, minutes = match.groups()
    return f"UTC{sign}{hours}:{minutes}"


def _provider(source: dict[str, Any]) -> str:
    return source.get("provider") or "unknown"


def _source(source: dict[str, Any]) -> str:
    writer = source.get("source")
    provider = _provider(source)
    return f"open-wearables:{provider}" + (f"/{writer}" if writer and writer != provider else "")


def _device(source: dict[str, Any]) -> str | None:
    """The device a row names, or None if it names no model and no id. A different device id is a
    different device, so a swap between two watches of the same model still starts a new
    baseline."""
    model, device_id = source.get("device"), source.get("device_id")
    if not model and not device_id:
        return None
    return f"{_provider(source)}/{model or 'unknown'}" + (f"/{device_id}" if device_id else "")


@dataclass
class _Row:
    day: date
    metric: Metric
    value: float
    source: dict[str, Any]


def _devices(rows: list[_Row], fetched: Fetched) -> list[str]:
    """The device of each row.

    Open Wearables stores some rows without a device: a WHOOP recovery score, for one, has no data
    source, so its resting heart rate and HRV come back with only the provider. Since a new device
    starts a new baseline, such a row is taken to come from the device the same provider last named
    for the same metric, or, before the first named one, from the first one named after it. If the
    provider never names one, the row keeps the provider and its device type, such as `oura/ring`.
    """
    devices: list[str] = [""] * len(rows)
    series: dict[tuple[str, Metric], list[int]] = {}
    for i, row in enumerate(rows):
        series.setdefault((_provider(row.source), row.metric), []).append(i)
    for (provider, metric), indices in series.items():
        indices.sort(key=lambda i: rows[i].day)
        named = [_device(rows[i].source) for i in indices]
        kinds = [rows[i].source.get("device_type") for i in indices]
        current = next((d for d in named if d), None)
        if current is None:
            current = f"{provider}/{next((k for k in kinds if k), 'unknown')}"
        for i, device in zip(indices, named, strict=True):
            if device is None:
                fetched.unnamed_device[metric.value] += 1
            else:
                current = device
            devices[i] = current
    return devices


def _zones(rows: Iterator[dict[str, Any]], fetched: Fetched) -> dict[date, str]:
    zones = {}
    for row in rows:
        fetched.rows["sleep"] += 1
        if row.get("zone_offset"):
            try:
                day = date.fromisoformat(row["date"])
            except (KeyError, TypeError, ValueError):
                raise OpenWearablesError("sleep: a row whose date is not readable") from None
            zones[day] = zone(row["zone_offset"])
    return zones


def _zone_for(day: date, zones: dict[date, str], default: str) -> str:
    """The zone of the day, or of the closest earlier day that has one, or else of the first
    day that has one. A day without a sleep summary keeps the zone the person was last seen in."""
    if day in zones:
        return zones[day]
    earlier = [d for d in zones if d < day]
    if earlier:
        return zones[max(earlier)]
    return zones[min(zones)] if zones else default


RECOVERY = (
    (Metric.SLEEP_DURATION, "sleep_duration_seconds", 1 / 60),
    (Metric.RESTING_HEART_RATE, "resting_heart_rate_bpm", 1.0),
    (Metric.HRV_RMSSD, "avg_hrv_rmssd_ms", 1.0),
)


def fetch(
    client: Client,
    user_id: str,
    start: date,
    end: date,
    person_id: str | None = None,
    timezone: str = "UTC+00:00",
) -> Fetched:
    """Daily observations for one Open Wearables user, from `start` to `end` inclusive.

    `timezone` is used only when the API gives no time zone for any day.
    """
    person = person_id or user_id
    user = urllib.parse.quote(user_id, safe="")
    params = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    fetched = Fetched([])
    zones = _zones(client.pages(f"/users/{user}/summaries/sleep", params), fetched)
    kept: list[_Row] = []
    seen: set[tuple[date, Metric]] = set()

    def add(row: dict[str, Any], metric: Metric, amount: Any, factor: float) -> None:
        if amount is None:
            return
        try:
            day, value = date.fromisoformat(row["date"]), float(amount) * factor
        except (KeyError, TypeError, ValueError):
            message = f"{metric.value}: a row whose date or value is not readable"
            raise OpenWearablesError(message) from None
        if (day, metric) in seen:
            fetched.skipped[f"{metric.value}: second row for the same day"] += 1
            return
        seen.add((day, metric))
        kept.append(_Row(day, metric, value, row.get("source") or {}))

    for row in client.pages(f"/users/{user}/summaries/recovery", params):
        fetched.rows["recovery"] += 1
        for metric, key, factor in RECOVERY:
            add(row, metric, row.get(key), factor)
        if row.get("avg_hrv_rmssd_ms") is None and row.get("avg_hrv_sdnn_ms") is not None:
            # SDNN is a different measure of HRV; mixing it into an RMSSD baseline would make
            # a change of method look like a change in the person.
            fetched.skipped["hrv: only SDNN given, not RMSSD"] += 1
    for row in client.pages(f"/users/{user}/summaries/activity", params):
        fetched.rows["activity"] += 1
        add(row, Metric.STEPS, row.get("steps"), 1.0)
    for row, device in zip(kept, _devices(kept, fetched), strict=True):
        where = _zone_for(row.day, zones, timezone)
        try:
            observation = Observation(
                person, row.day, row.metric, row.value, _source(row.source), device, where
            )
        except ValueError as exc:  # the messages of Observation never repeat the value
            raise OpenWearablesError(f"{row.metric.value} on {row.day}: {exc}") from None
        fetched.observations.append(observation)
    fetched.observations.sort(key=lambda o: (o.day, o.metric.value))
    return fetched
