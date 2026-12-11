"""`bodybaseline listen`: receive Open Wearables notifications, then fetch and update.

Open Wearables sends notifications through Svix. bodybaseline acts on two kinds, which carry no
health value: `sync.completed`, sent when a sync run for a user ends, and
`sync.data_type.completed`, sent when one data type of a stored run is in, with the span the run
wrote. A notification only says that a user's data may have changed. The data is then read from
the API, the same daily summaries `fetch` reads, and merged with `update`. Of the notification
itself only the type, the user and that span are used. The notifications that carry samples
(`heart_rate.created` and the like) are not needed; one that comes anyway is ignored.

Every notification is checked before it is read: its Svix signature, made with the endpoint's
secret, and its timestamp, which must be within five minutes of now. bodybaseline answers 204
only once the data file is written, and an error when it could not be, so that Svix sends the
notification again later. An update with the same data writes nothing, so a notification that
comes twice does no harm; one already handled is answered at once.

Which Open Wearables user is which person comes from a users file, read again for every
notification, so a person erased from it is not fetched again.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from bodybaseline import openwearables, update
from bodybaseline.daily import DataError
from bodybaseline.rules import Rules
from bodybaseline.safety import SafetyRules

SECRET_VARIABLE = "OPEN_WEARABLES_WEBHOOK_SECRET"
USERS_SCHEMA = openwearables.USERS_SCHEMA
EVENTS = ("sync.completed", "sync.data_type.completed")
NEW_DATA = ("success", "partial")  # the sync outcomes Open Wearables counts as bringing data
TOLERANCE_S = 5 * 60
MAX_BODY = 2 * 1024 * 1024  # Open Wearables keeps a notification under 1 MB
REMEMBERED = 10_000


class Refused(Exception):
    """A notification answered with an error: the HTTP status, and why, with no value in it."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def key_of(secret: str) -> bytes:
    """The signing key of an endpoint secret (`whsec_` and the key in base64)."""
    if not secret.startswith("whsec_"):
        raise DataError(f"${SECRET_VARIABLE} must hold the endpoint's secret, starting whsec_")
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except binascii.Error:
        raise DataError(f"${SECRET_VARIABLE} is not a whsec_ secret in base64") from None
    if not key:
        raise DataError(f"${SECRET_VARIABLE} holds an empty key")
    return key


def signature(key: bytes, message_id: str, timestamp: str, body: bytes) -> str:
    """The Svix signature of a notification: HMAC-SHA256 of `id.timestamp.body`, in base64."""
    signed = f"{message_id}.{timestamp}.".encode() + body
    return base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()


class Verifier:
    """Checks that a notification was signed with the endpoint's secret, and recently."""

    def __init__(self, key: bytes, clock: Callable[[], float] = time.time):
        self.key = key
        self.clock = clock

    def check(self, headers: Mapping[str, str], body: bytes) -> str:
        """The notification's id, or Refused. `headers` has lower-case names."""
        message_id = headers.get("svix-id", "")
        timestamp = headers.get("svix-timestamp", "")
        signatures = headers.get("svix-signature", "")
        if not (message_id and timestamp and signatures):
            raise Refused(401, "no Svix signature")
        try:
            sent = int(timestamp)
        except ValueError:
            raise Refused(401, "a timestamp that is not a number") from None
        if abs(self.clock() - sent) > TOLERANCE_S:
            raise Refused(401, "a timestamp more than five minutes from now")
        expected = signature(self.key, message_id, timestamp, body).encode()
        given = [s.split(",", 1)[1] for s in signatures.split() if s.startswith("v1,")]
        if not any(hmac.compare_digest(expected, g.encode()) for g in given):
            raise Refused(401, "a signature that does not match")
        return message_id


@dataclass(frozen=True)
class Notice:
    """What a notification asks for: the event, the Open Wearables user, and the days a run
    wrote, when it says."""

    event: str
    user_id: str
    written: tuple[date, date] | None = None


def notice(body: bytes) -> tuple[str, Notice | None]:
    """The notification's type, and what it asks for, or None when it is not one to act on."""
    try:
        payload = json.loads(body)
    except ValueError:
        raise Refused(400, "a body that is not JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise Refused(400, "a notification with no type")
    event = payload["type"]
    data = payload.get("data")
    if event not in EVENTS or not isinstance(data, dict):
        return event, None
    if event == "sync.completed" and data.get("status") not in NEW_DATA:
        return event, None
    user = data.get("user_id")
    if not isinstance(user, str) or not user:
        raise Refused(400, "a notification with no user")
    span = data.get("written") if event == "sync.data_type.completed" else None
    if not (isinstance(span, dict) and span.get("start") and span.get("end")):
        return event, Notice(event, user)
    try:
        start = datetime.fromisoformat(span["start"]).date()
        end = datetime.fromisoformat(span["end"]).date()
    except (TypeError, ValueError):
        raise Refused(400, "a written span that is not a date") from None
    return event, Notice(event, user, (start, end))


def period(found: Notice, today: date, days: int) -> tuple[date, date]:
    """The days to fetch again. With the span a run wrote: that span and a day on each side, as
    a daily summary is dated by the person's own day and the span is in UTC. Otherwise the last
    `days` days and tomorrow, as a person east of UTC is already a day ahead."""
    if found.written:
        start, end = found.written
        return start - timedelta(1), end + timedelta(1)
    return today - timedelta(days - 1), today + timedelta(1)


def read_users(path: str | Path) -> dict[str, str]:
    """Open Wearables user id -> person id, from a users file."""
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("schema") != USERS_SCHEMA:
        raise DataError(f"{path} is not a users file (schema {USERS_SCHEMA})")
    users: dict[str, str] = {}
    for entry in document["users"]:
        user, person = entry["user_id"], entry["person_id"]
        if not (isinstance(user, str) and isinstance(person, str) and user and person):
            raise DataError(f"{path}: every entry needs a user_id and a person_id")
        if user in users or person in users.values():
            raise DataError(f"{path}: each user and each person may appear once")
        users[user] = person
    return users


def utc_today() -> date:
    return datetime.now(UTC).date()


class Listener:
    """Handles notifications one at a time: check, fetch, update, and say what changed."""

    def __init__(
        self,
        data: str | Path,
        users: str | Path,
        client: openwearables.Client,
        verifier: Verifier,
        rules: Rules,
        safety_rules: SafetyRules,
        days: int = 7,
        today: Callable[[], date] = utc_today,
        say: Callable[[str], None] = print,
    ):
        self.data = Path(data)
        self.users = Path(users)
        self.client = client
        self.verifier = verifier
        self.rules = rules
        self.safety_rules = safety_rules
        self.days = days
        self.today = today
        self.say = say
        self.handled: OrderedDict[str, None] = OrderedDict()

    def receive(self, headers: Mapping[str, str], body: bytes) -> int:
        """Handle one notification, and give the HTTP status to answer with."""
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            message_id = self.verifier.check(headers, body)
            if message_id in self.handled:
                self.say(f"{stamp} already handled; answered again")
                return 204
            self.act(body, stamp)
        except Refused as refused:
            self.say(f"{stamp} answered {refused.status}: {refused.reason}")
            return refused.status
        except Exception as exc:  # the type only: a message could hold anything
            self.say(f"{stamp} answered 500: {type(exc).__name__}")
            return 500
        self.handled[message_id] = None
        if len(self.handled) > REMEMBERED:
            self.handled.popitem(last=False)
        return 204

    def act(self, body: bytes, stamp: str) -> None:
        event, found = notice(body)
        if found is None:
            self.say(f"{stamp} {event}: ignored, nothing to fetch")
            return
        try:
            users = read_users(self.users)
        except (OSError, ValueError, KeyError, TypeError):
            raise Refused(503, f"the users file {self.users} cannot be read") from None
        person = users.get(found.user_id)
        if person is None:
            self.say(f"{stamp} {event}: ignored, the user is not in {self.users}")
            return
        start, end = period(found, self.today(), self.days)
        try:
            fetched = openwearables.fetch(self.client, found.user_id, start, end, person)
        except openwearables.OpenWearablesError as exc:
            raise Refused(503, str(exc)) from None
        try:
            changes = update.apply(
                self.data, fetched.observations, start, end, self.rules, self.safety_rules, person
            )
        except DataError as exc:
            raise Refused(500, str(exc)) from None
        written = f"wrote {self.data}" if changes.data_changed else "nothing to write"
        self.say(f"{stamp} {event}: {written}")
        for line in changes.lines():
            self.say(f"  {line}")


def server(listener: Listener, host: str, port: int) -> HTTPServer:
    """An HTTP server that hands every POST to the listener, one at a time."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "bodybaseline"
        sys_version = ""
        timeout = 30  # a client that stops sending does not hold the listener

        def do_POST(self) -> None:  # noqa: N802 (the name http.server calls)
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self.answer(411)
                return
            if not 0 <= size <= MAX_BODY:
                self.answer(413)
                return
            body = self.rfile.read(size)
            headers = {name.lower(): value for name, value in self.headers.items()}
            self.answer(listener.receive(headers, body))

        def do_GET(self) -> None:  # noqa: N802
            self.answer(405)

        def answer(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            if status in (411, 413, 405):
                self.close_connection = True

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            """The listener says what happened; no addresses or paths are logged."""

    return HTTPServer((host, port), Handler)
