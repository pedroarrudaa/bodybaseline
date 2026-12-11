"""`bodybaseline listen`: Open Wearables notifications, checked, then fetch and update."""

import base64
import contextlib
import hashlib
import io
import json
import os
import threading
import urllib.error
import urllib.request
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import pytest

from bodybaseline import daily, listen, rules, safety
from bodybaseline import openwearables as ow
from bodybaseline.cli import main

RULES = rules.load()
SAFETY = safety.load()
SECRET = "whsec_" + base64.b64encode(b"a made-up key, 24 bytes!").decode()
USER = "6f1c2e0a-1111-4222-8333-944455556666"  # a made-up id
NOW = 1_773_964_800  # 2026-03-20 00:00 UTC
TODAY = date(2026, 3, 20)
WATCH = {"provider": "garmin", "source": "garmin", "device": "fenix 8", "device_id": "A1"}
CANARY = 98_765  # a step count that must never be printed


class Api:
    """Synthetic daily summaries for one user, by day, served for the dates asked for."""

    def __init__(self, last: date, first: date = TODAY - timedelta(40)):
        self.days = {first + timedelta(i): 9000 + i for i in range((last - first).days + 1)}
        self.status = 200
        self.requests: list[dict[str, str]] = []

    def __call__(self, url, headers):
        parsed = urlparse(url)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.requests.append(query)
        if self.status != 200:
            return self.status, b'{"detail": "down"}'
        start = date.fromisoformat(query["start_date"])
        end = date.fromisoformat(query["end_date"])
        days = [d for d in sorted(self.days) if start <= d <= end]
        table = parsed.path.rsplit("/", 1)[-1]
        rows = {
            "recovery": [
                {
                    "date": d.isoformat(),
                    "source": WATCH,
                    "sleep_duration_seconds": 27000,
                    "resting_heart_rate_bpm": 52,
                    "avg_hrv_rmssd_ms": 61.5,
                }
                for d in days
            ],
            "activity": [
                {"date": d.isoformat(), "source": WATCH, "steps": self.days[d]} for d in days
            ],
            "sleep": [{"date": d.isoformat(), "zone_offset": "+00:00"} for d in days],
        }[table]
        page = {"data": rows, "pagination": {"next_cursor": None, "has_more": False}}
        return 200, json.dumps(page).encode()


def signed(body: bytes, message_id="msg_1", at=NOW, secret=SECRET) -> dict[str, str]:
    timestamp = str(at)
    sig = listen.signature(listen.key_of(secret), message_id, timestamp, body)
    return {"svix-id": message_id, "svix-timestamp": timestamp, "svix-signature": f"v1,{sig}"}


def notification(event="sync.completed", **data) -> bytes:
    content = {"user_id": USER, "status": "success", **data}
    return json.dumps({"type": event, "data": content}).encode()


@pytest.fixture
def setup(tmp_path):
    """A daily file fetched up to three days ago, the users file, and the API a day later."""
    api = Api(last=TODAY - timedelta(3))
    client = ow.Client("http://ow.local/", "sk-test", transport=api)
    first = TODAY - timedelta(40)
    data = tmp_path / "daily.csv"
    daily.write(ow.fetch(client, USER, first, TODAY, "alex").observations, data)
    users = tmp_path / "users.json"
    entries = [{"user_id": USER, "person_id": "alex"}]
    users.write_text(json.dumps({"schema": ow.USERS_SCHEMA, "users": entries}))
    api.days |= {TODAY - timedelta(2): CANARY, TODAY - timedelta(1): 9100}
    api.days[TODAY - timedelta(5)] = 9500  # a value the provider revised
    api.requests.clear()
    said: list[str] = []
    listener = listen.Listener(
        data,
        users,
        client,
        listen.Verifier(listen.key_of(SECRET), clock=lambda: NOW),
        RULES,
        SAFETY,
        today=lambda: TODAY,
        say=said.append,
    )
    return listener, api, data, said


def test_the_signature_is_the_one_svix_documents():
    # The example in Svix's guide to verifying webhooks by hand.
    key = listen.key_of("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
    sig = listen.signature(
        key, "msg_p5jXN8AQM9LWM0D4loKWxJek", "1614265330", b'{"test": 2432232314}'
    )
    assert sig == "g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


@pytest.mark.parametrize(
    "secret", ["", "MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "whsec_not*base64", "whsec_"]
)
def test_a_secret_that_is_not_a_whsec_key_is_refused(secret):
    with pytest.raises(daily.DataError, match=listen.SECRET_VARIABLE):
        listen.key_of(secret)


def unsigned(headers):
    return {k: v for k, v in headers.items() if k != "svix-signature"}


@pytest.mark.parametrize(
    "change",
    [
        lambda body, headers: (body, unsigned(headers)),
        lambda body, headers: (body.replace(b"success", b"partial"), headers),
        lambda body, headers: (body, signed(body, secret="whsec_" + "QUJD" * 8)),
        lambda body, headers: (body, signed(body, at=NOW - 301)),
        lambda body, headers: (body, signed(body, at=NOW + 301)),
        lambda body, headers: (body, headers | {"svix-timestamp": "soon"}),
        lambda body, headers: (body, headers | {"svix-id": "msg_2"}),
        lambda body, headers: (body, {**headers, "svix-signature": "v2," + "A" * 44}),
        lambda body, headers: (b"not json", signed(b"other")),
    ],
    ids=[
        "no signature",
        "body changed",
        "another secret",
        "too old",
        "from the future",
        "timestamp not a number",
        "another id",
        "another scheme",
        "unsigned bad body",
    ],
)
def test_a_notification_is_checked_before_it_is_read(setup, change):
    listener, api, data, said = setup
    body, headers = change(notification(), signed(notification()))
    before = data.read_bytes()
    assert listener.receive(headers, body) == 401
    assert api.requests == [] and data.read_bytes() == before
    assert "answered 401" in said[-1] and "success" not in said[-1]


def test_one_good_signature_among_several_is_enough(setup):
    """Svix sends several signatures while a secret is being rotated."""
    listener, _, _, _ = setup
    body = notification()
    headers = signed(body)
    headers["svix-signature"] = "v1,AAAA " + headers["svix-signature"]
    assert listener.receive(headers, body) == 204


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (notification(), listen.Notice("sync.completed", USER)),
        (notification(status="partial"), listen.Notice("sync.completed", USER)),
        (notification(status="skipped"), None),
        (notification(status="failed"), None),
        (
            notification(
                "sync.data_type.completed",
                written={"start": "2026-01-01T06:00:00+00:00", "end": "2026-03-01T23:59:00+00:00"},
            ),
            listen.Notice("sync.data_type.completed", USER, (date(2026, 1, 1), date(2026, 3, 1))),
        ),
        (
            notification("sync.data_type.completed", written=None),
            listen.Notice("sync.data_type.completed", USER),
        ),
        (notification("heart_rate.created", samples=[{"value": CANARY}]), None),
        (notification("connection.revoked"), None),
    ],
)
def test_only_the_type_the_user_and_the_written_span_are_read(body, expected):
    assert listen.notice(body)[1] == expected


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"data": {}}', notification(user_id=""), notification(user_id=7)],
)
def test_a_signed_notification_that_makes_no_sense_is_a_bad_request(body):
    with pytest.raises(listen.Refused) as refused:
        listen.notice(body)
    assert refused.value.status == 400


def test_the_days_fetched_again():
    span = listen.Notice("sync.data_type.completed", USER, (date(2026, 1, 1), date(2026, 3, 1)))
    assert listen.period(span, TODAY, 7) == (date(2025, 12, 31), date(2026, 3, 2))
    assert listen.period(listen.Notice("sync.completed", USER), TODAY, 7) == (
        date(2026, 3, 14),
        date(2026, 3, 21),
    )


def test_a_sync_brings_the_last_days_up_to_date(setup):
    listener, api, data, said = setup
    body = notification()
    assert listener.receive(signed(body), body) == 204
    # The last 7 days and tomorrow, each table read once.
    assert {(q["start_date"], q["end_date"]) for q in api.requests} == {
        ("2026-03-14", "2026-03-21")
    }
    client = ow.Client("http://ow.local/", "sk-test", transport=api)
    everything = ow.fetch(client, USER, TODAY - timedelta(40), TODAY, "alex").observations
    assert sorted(daily.read(data), key=by_day) == sorted(everything, key=by_day)
    text = "\n".join(said)
    assert "sync.completed: wrote" in text
    assert "alex, 2026-03-14 to 2026-03-21: 8 rows added, 1 changed, 0 removed" in text
    assert str(CANARY) not in text and "9500" not in text


def by_day(o):
    return (o.day, o.metric.value)


def test_the_same_notification_twice_is_fetched_once(setup):
    listener, api, data, said = setup
    body = notification()
    assert listener.receive(signed(body), body) == 204
    asked = len(api.requests)
    written = data.stat().st_mtime_ns
    # Svix sends it again, newly signed, with the same id.
    assert listener.receive(signed(body), body) == 204
    assert len(api.requests) == asked and data.stat().st_mtime_ns == written
    assert said[-1].endswith("already handled; answered again")


def test_another_notification_with_the_same_data_writes_nothing(setup):
    listener, _, data, said = setup
    body = notification()
    assert listener.receive(signed(body), body) == 204
    written = data.stat().st_mtime_ns
    assert listener.receive(signed(body, message_id="msg_2"), body) == 204
    assert data.stat().st_mtime_ns == written
    assert any(line.endswith("sync.completed: nothing to write") for line in said)


def test_a_written_span_is_fetched_with_a_day_on_each_side(setup):
    listener, api, _, _ = setup
    span = {"start": "2026-03-17T22:10:00+00:00", "end": "2026-03-19T07:00:00+00:00"}
    body = notification("sync.data_type.completed", data_type="steps", written=span)
    assert listener.receive(signed(body), body) == 204
    assert {(q["start_date"], q["end_date"]) for q in api.requests} == {
        ("2026-03-16", "2026-03-20")
    }


@pytest.mark.parametrize(
    "body",
    [
        notification(user_id="0d9e8f7a-2222-4333-8444-555566667777"),
        notification("heart_rate.created", samples=[{"value": CANARY}]),
        notification(status="skipped"),
    ],
    ids=["a user not in the file", "a notification with samples", "a sync that saved nothing"],
)
def test_what_is_not_for_bodybaseline_is_answered_and_left(setup, body):
    listener, api, data, said = setup
    before = data.read_bytes()
    assert listener.receive(signed(body), body) == 204
    assert api.requests == [] and data.read_bytes() == before
    assert "ignored" in said[-1] and USER not in said[-1] and str(CANARY) not in said[-1]


def test_an_erased_person_is_not_fetched_again(setup, tmp_path):
    listener, api, data, said = setup
    users = tmp_path / "users.json"
    os.chmod(users, 0o600)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["erase", "alex", str(users), str(data), "--receipt", str(tmp_path / "r.json")])
    assert code == 0, out.getvalue()
    assert json.loads(users.read_text())["users"] == []
    assert users.stat().st_mode & 0o777 == 0o600
    body = notification()
    assert listener.receive(signed(body), body) == 204
    assert api.requests == []
    assert said[-1].endswith(f"ignored, the user is not in {users}")


def test_when_open_wearables_cannot_be_read_svix_is_asked_to_try_again(setup):
    listener, api, data, said = setup
    api.status = 500
    before = data.read_bytes()
    body = notification()
    assert listener.receive(signed(body), body) == 503
    assert data.read_bytes() == before
    assert "answered 503" in said[-1] and "sk-test" not in said[-1]
    # The same notification, sent again once the API is back, is handled: it was not taken
    # as done.
    api.status = 200
    assert listener.receive(signed(body), body) == 204
    assert data.read_bytes() != before


def test_an_unreadable_users_file_is_an_error_to_try_again(setup, tmp_path):
    listener, api, _, _ = setup
    (tmp_path / "users.json").write_text("{")
    body = notification()
    assert listener.receive(signed(body), body) == 503
    assert api.requests == []


def test_over_real_http(setup):
    listener, _, data, _ = setup
    httpd = listen.server(listener, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    def post(body: bytes, headers: dict[str, str]) -> int:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            return exc.code

    try:
        body = notification()
        before = hashlib.sha256(data.read_bytes()).hexdigest()
        assert post(body, {"Content-Type": "application/json"}) == 401
        assert post(body, signed(body) | {"Content-Type": "application/json"}) == 204
        assert hashlib.sha256(data.read_bytes()).hexdigest() != before
        with pytest.raises(urllib.error.HTTPError) as got:
            urllib.request.urlopen(url, timeout=5)
        assert got.value.code == 405
    finally:
        httpd.shutdown()
        httpd.server_close()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize(
    ("secret", "message"),
    [(None, "is not set"), ("not-a-secret", "starting whsec_")],
)
def test_the_command_needs_the_endpoint_secret(setup, monkeypatch, tmp_path, secret, message):
    _, _, data, _ = setup
    monkeypatch.delenv(listen.SECRET_VARIABLE, raising=False)
    if secret is not None:
        monkeypatch.setenv(listen.SECRET_VARIABLE, secret)
    argv = ["listen", data, "--users", tmp_path / "users.json", "--url", "http://ow.local"]
    code, _, err = run(argv)
    assert code == 2 and message in err


def test_the_command_checks_its_files_before_listening(setup, monkeypatch, tmp_path):
    _, _, data, _ = setup
    monkeypatch.setenv(listen.SECRET_VARIABLE, SECRET)
    users = tmp_path / "users.json"
    code, _, err = run(["listen", tmp_path / "none.csv", "--users", users, "--url", "http://x"])
    assert code == 2 and "make the first one with fetch" in err
    users.write_text('{"schema": "bodybaseline.users/1", "users": [{"user_id": "a"}]}')
    code, _, err = run(["listen", data, "--users", users, "--url", "http://x"])
    assert code == 2 and "is not a users file" in err
    twice = [{"user_id": "a", "person_id": "p"}, {"user_id": "b", "person_id": "p"}]
    users.write_text(json.dumps({"schema": ow.USERS_SCHEMA, "users": twice}))
    code, _, err = run(["listen", data, "--users", users, "--url", "http://x"])
    assert code == 2 and "may appear once" in err
