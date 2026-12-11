import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from bodybaseline import daily
from bodybaseline import openwearables as ow
from bodybaseline.cli import main
from bodybaseline.daily import Metric

USER = "6f1c2e0a-1111-4222-8333-944455556666"  # a made-up id
WATCH = {"provider": "garmin", "source": "garmin", "device": "fenix 8", "device_id": "A1"}


def recovery(day, sleep=27000, rhr=52, rmssd=61.5, sdnn=None, source=WATCH):
    return {
        "date": day,
        "source": source,
        "sleep_duration_seconds": sleep,
        "resting_heart_rate_bpm": rhr,
        "avg_hrv_rmssd_ms": rmssd,
        "avg_hrv_sdnn_ms": sdnn,
    }


class FakeApi:
    """Serves synthetic summaries in pages of `size` rows, like the real API."""

    def __init__(self, tables, size=2, status=200):
        self.tables = tables
        self.size = size
        self.status = status
        self.requests = []

    def __call__(self, url, headers):
        self.requests.append((url, headers))
        if self.status != 200:
            return self.status, b'{"detail":"Invalid API key"}'
        parsed = urlparse(url)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        table = self.tables.get(parsed.path.rsplit("/", 1)[-1], [])
        offset = int(query.get("cursor", "0"))
        rows = table[offset : offset + self.size]
        more = offset + self.size < len(table)
        page = {
            "data": rows,
            "pagination": {
                "next_cursor": str(offset + self.size) if more else None,
                "has_more": more,
            },
            "metadata": {},
        }
        return 200, json.dumps(page).encode()


def client(api):
    return ow.Client("http://ow.local/", "sk-test", transport=api)


def test_reads_all_pages_and_maps_units():
    api = FakeApi(
        {
            "recovery": [recovery(f"2026-03-0{d}") for d in range(1, 6)],
            "activity": [
                {"date": f"2026-03-0{d}", "source": WATCH, "steps": 9000 + d} for d in range(1, 6)
            ],
            "sleep": [{"date": "2026-03-01", "zone_offset": "+01:00"}],
        }
    )
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 5), person_id="alex")
    assert len(fetched.observations) == 20
    first = {o.metric: o for o in fetched.observations if o.day == date(2026, 3, 1)}
    assert first[Metric.SLEEP_DURATION].value == 450  # 27,000 seconds
    assert first[Metric.RESTING_HEART_RATE].value == 52
    assert first[Metric.HRV_RMSSD].value == 61.5
    assert first[Metric.STEPS].value == 9001
    assert {o.person_id for o in fetched.observations} == {"alex"}
    assert {o.timezone for o in fetched.observations} == {"UTC+01:00"}
    assert first[Metric.STEPS].device == "garmin/fenix 8/A1"
    assert fetched.rows == {"recovery": 5, "activity": 5, "sleep": 1}
    # Three pages of recovery, three of activity, one of sleep; the key in a header, not the URL.
    assert len(api.requests) == 7
    for url, headers in api.requests:
        assert headers[ow.KEY_HEADER] == "sk-test" and "sk-test" not in url
        assert "start_date=2026-03-01" in url and "end_date=2026-03-05" in url
        assert "limit=1000" in url


def test_missing_values_stay_missing_and_sdnn_is_not_used():
    api = FakeApi(
        {
            "recovery": [
                recovery("2026-03-01", sleep=None),
                recovery("2026-03-02", rmssd=None, sdnn=48.0),
            ]
        }
    )
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 2))
    metrics = sorted((o.day.day, o.metric.value) for o in fetched.observations)
    assert metrics == [
        (1, "hrv_rmssd"),
        (1, "resting_heart_rate"),
        (2, "resting_heart_rate"),
        (2, "sleep_duration"),
    ]
    assert fetched.skipped == {"hrv: only SDNN given, not RMSSD": 1}
    assert {o.person_id for o in fetched.observations} == {USER}


def test_time_zone_is_carried_to_days_without_a_sleep_summary():
    api = FakeApi(
        {
            "recovery": [recovery(f"2026-03-0{d}") for d in range(1, 6)],
            "sleep": [
                {"date": "2026-03-02", "zone_offset": "+01:00"},
                {"date": "2026-03-04", "zone_offset": "-05:00"},
            ],
        }
    )
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 5))
    zones = {o.day.day: o.timezone for o in fetched.observations}
    assert zones == {1: "UTC+01:00", 2: "UTC+01:00", 3: "UTC+01:00", 4: "UTC-05:00", 5: "UTC-05:00"}


def test_a_new_device_id_is_a_new_device():
    other = {**WATCH, "device_id": "B2"}
    api = FakeApi({"recovery": [recovery("2026-03-01"), recovery("2026-03-02", source=other)]})
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 2))
    assert len({o.device for o in fetched.observations}) == 2


def test_a_row_without_a_device_keeps_the_device_last_named():
    """Like a WHOOP recovery score, which Open Wearables stores without a data source."""
    bare = {"provider": "whoop", "source": "whoop"}
    band = {**bare, "device": "band 4"}
    ring = {"provider": "oura", "source": "oura", "device_type": "ring"}
    days = {1: bare, 2: band, 3: bare, 4: {**bare, "device_type": "band"}, 5: band}
    api = FakeApi(
        {
            "recovery": [recovery(f"2026-03-0{d}", sleep=None, source=s) for d, s in days.items()],
            "activity": [{"date": "2026-03-01", "source": ring, "steps": 8000}],
        }
    )
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 5))
    devices = {(o.metric, o.day.day): o.device for o in fetched.observations}
    assert {devices[Metric.RESTING_HEART_RATE, d] for d in days} == {"whoop/band 4"}
    assert devices[Metric.STEPS, 1] == "oura/ring"
    assert fetched.unnamed_device == {"resting_heart_rate": 3, "hrv_rmssd": 3, "steps": 1}


def test_a_second_row_for_the_same_day_is_skipped():
    api = FakeApi({"recovery": [recovery("2026-03-01"), recovery("2026-03-01", rhr=70)]})
    fetched = ow.fetch(client(api), USER, date(2026, 3, 1), date(2026, 3, 1))
    (rhr,) = [o for o in fetched.observations if o.metric is Metric.RESTING_HEART_RATE]
    assert rhr.value == 52
    assert fetched.skipped["resting_heart_rate: second row for the same day"] == 1


def test_errors_never_show_the_key():
    with pytest.raises(ow.OpenWearablesError, match="HTTP 401") as caught:
        ow.fetch(client(FakeApi({}, status=401)), USER, date(2026, 3, 1), date(2026, 3, 2))
    assert "sk-test" not in str(caught.value)
    with pytest.raises(ow.OpenWearablesError, match="no API key"):
        ow.Client("http://ow.local", "")


def test_a_repeated_cursor_stops_the_loop():
    def stuck(url, headers):
        page = {"data": [], "pagination": {"next_cursor": "same", "has_more": True}}
        return 200, json.dumps(page).encode()

    with pytest.raises(ow.OpenWearablesError, match="same cursor"):
        list(ow.Client("http://ow.local", "k", transport=stuck).pages("/x", {}))


@pytest.mark.parametrize(
    ("offset", "expected"),
    [("+02:00", "UTC+02:00"), ("-0530", "UTC-05:30"), ("Z", "UTC+00:00")],
)
def test_zone(offset, expected):
    assert ow.zone(offset) == expected


def test_over_real_http():
    """The standard-library transport against a local stub: header, path and pagination."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get(ow.KEY_HEADER)))
            name = urlparse(self.path).path.rsplit("/", 1)[-1]
            rows = [recovery("2026-03-01")] if name == "recovery" else []
            body = json.dumps({"data": rows, "pagination": {"has_more": False}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api = ow.Client(f"http://127.0.0.1:{server.server_address[1]}", "sk-local")
        fetched = ow.fetch(api, USER, date(2026, 3, 1), date(2026, 3, 1))
    finally:
        server.shutdown()
        server.server_close()
    assert len(fetched.observations) == 3
    assert [p.split("?")[0] for p, _ in seen] == [
        f"/api/v1/users/{USER}/summaries/{name}" for name in ("sleep", "recovery", "activity")
    ]
    assert {key for _, key in seen} == {"sk-local"}


def test_fetch_command(tmp_path, capsys, monkeypatch):
    api = FakeApi({"recovery": [recovery("2026-03-01"), recovery("2026-03-02", rmssd=None)]})
    monkeypatch.setattr(ow, "urllib_transport", lambda timeout_s=30.0: api)
    monkeypatch.setenv(ow.KEY_VARIABLE, "sk-env")
    out = tmp_path / "ow" / "daily.csv"
    argv = ["fetch", "--url", "http://ow.local", "--user", USER, "--person", "alex"]
    argv += ["--from", "2026-03-01", "--to", "2026-03-02", "--out", str(out)]
    assert main(argv) == 0
    printed = capsys.readouterr().out
    assert "5 values on 2 days, 2026-03-01 to 2026-03-02" in printed
    assert "rows read: recovery 2" in printed and "sk-env" not in printed
    observations = daily.read(out)
    assert {o.person_id for o in observations} == {"alex"} and len(observations) == 5
    assert {headers[ow.KEY_HEADER] for _, headers in api.requests} == {"sk-env"}

    monkeypatch.delenv(ow.KEY_VARIABLE)
    assert main(argv) == 2
    assert f"no API key: set {ow.KEY_VARIABLE}" in capsys.readouterr().err


def test_unreachable_server():
    api = ow.Client("http://127.0.0.1:9", "k", transport=ow.urllib_transport(timeout_s=2))
    with pytest.raises(ow.OpenWearablesError, match="cannot reach"):
        list(api.pages("/x", {}))
