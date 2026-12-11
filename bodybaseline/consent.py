"""Consent: a person's choice that a model may write their advice from their findings.

A product asks each person and keeps every answer as an event: consent given, with the version of
the text the person agreed to, or consent withdrawn. Right before a model call, bodybaseline takes
the person's latest event at that moment. Unless it is a consent given for this purpose, no model
is called: the person gets the fixed fallback message with the plain finding summaries, and
nothing leaves the machine.

The check is made when the call is made, not on the date of the advice: a person who withdraws
today is not sent to a model again, even for advice about an earlier day.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

SCHEMA = "bodybaseline.consent/1"
PURPOSE = "model_advice"
GIVEN = "given"
WITHDRAWN = "withdrawn"
SYNTHETIC = "synthetic"


class ConsentError(ValueError):
    """A consent file that cannot be read. The message names the file and the event."""


@dataclass(frozen=True, slots=True)
class Event:
    """One answer of one person: consent given or withdrawn, at a moment, for a purpose.

    Events for other purposes may sit in the same store; only `model_advice` is read here.
    """

    person_id: str
    action: str
    at: datetime
    text_version: str = ""
    purpose: str = PURPOSE

    def __post_init__(self) -> None:
        if not self.person_id:
            raise ValueError("person_id is empty")
        if not self.purpose:
            raise ValueError("purpose is empty")
        if self.action not in (GIVEN, WITHDRAWN):
            raise ValueError(f"action must be {GIVEN!r} or {WITHDRAWN!r}")
        if not isinstance(self.at, datetime) or self.at.utcoffset() is None:
            raise ValueError("at must be a date and time with a UTC offset")
        if self.action == GIVEN and not self.text_version:
            raise ValueError("a consent given needs the text_version the person agreed to")

    def as_dict(self) -> dict[str, Any]:
        record = {
            "person_id": self.person_id,
            "purpose": self.purpose,
            "action": self.action,
            "at": self.at.isoformat(),
        }
        return record | ({"text_version": self.text_version} if self.text_version else {})


def in_force(events: Iterable[Event], person_id: str, at: datetime | None = None) -> Event | None:
    """The consent `person_id` has given for model advice that holds at `at` (default: now), or
    None. None when the person has no event for this purpose before that moment, or when the
    latest one is a withdrawal. Of two events at the same moment, the withdrawal counts."""
    at = at or datetime.now(UTC)
    theirs = [e for e in events if e.person_id == person_id and e.purpose == PURPOSE and e.at <= at]
    if not theirs:
        return None
    latest = max(theirs, key=lambda e: (e.at, e.action == WITHDRAWN))
    return latest if latest.action == GIVEN else None


def synthetic(person_ids: Iterable[str], start: date) -> list[Event]:
    """Synthetic people cannot consent. These events stand in for the consent a product records,
    marked as synthetic, so that demos and evals run the same code path as a product."""
    at = datetime.combine(start, time(), UTC)
    return [Event(p, GIVEN, at, text_version=SYNTHETIC) for p in person_ids]


def read(path: str | Path) -> list[Event]:
    """Read {"schema": SCHEMA, "events": [...]}, each event with person_id, purpose, action, at
    (ISO 8601 with a UTC offset) and, for a consent given, text_version."""
    path = Path(path)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConsentError(f"{path}: not valid JSON: {exc}") from None
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise ConsentError(f"{path}: expected an object with schema {SCHEMA!r}")
    records = document.get("events")
    if not isinstance(records, list):
        raise ConsentError(f"{path}: 'events' must be a list")
    events = []
    for index, record in enumerate(records):
        where = f"{path}: event {index}"
        if not isinstance(record, dict):
            raise ConsentError(f"{where}: must be an object")
        absent = [k for k in ("person_id", "purpose", "action", "at") if k not in record]
        if absent:
            raise ConsentError(f"{where}: no {', '.join(absent)}")
        try:
            at = datetime.fromisoformat(str(record["at"]))
        except ValueError:
            message = f"{where}: at must be a time such as 2026-01-05T09:30:00+00:00"
            raise ConsentError(message) from None
        try:
            events.append(
                Event(
                    person_id=str(record["person_id"]),
                    action=str(record["action"]),
                    at=at,
                    text_version=str(record.get("text_version") or ""),
                    purpose=str(record["purpose"]),
                )
            )
        except ValueError as exc:
            raise ConsentError(f"{where}: {exc}") from None
    return events


def write(events: Iterable[Event], path: str | Path, note: str = "") -> None:
    document: dict[str, Any] = {"schema": SCHEMA}
    if note:
        document["note"] = note
    document["events"] = [e.as_dict() for e in events]
    Path(path).write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
