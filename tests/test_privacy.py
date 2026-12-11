"""No health value shows up in a diagnostic: an error message, stderr, a log record, or the note
that says why the advice fell back.

Each test plants a marker that cannot occur in real data, breaks something around it, runs the
commands, and looks for the marker in every diagnostic the failure leaves. Health values do
appear in what a command is asked to produce (what it prints as its result, the files it writes),
which is the point of the command; docs/privacy.md draws that line.
"""

import csv
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import bodybaseline
from bodybaseline import demo
from bodybaseline import openwearables as ow
from bodybaseline.cli import main
from bodybaseline.daily import FIELDS, SCHEMA

CANARY = "987654.321"


def leaks(text: str) -> bool:
    """Whether the marker is in a text, also when written as 987,654.321 or rounded."""
    return "987654" in text.replace(",", "")


@pytest.fixture
def diagnostics(capsys, caplog):
    """Run the CLI and return what it left: exit code, stdout, stderr and every log record at
    every level, from any logger."""
    caplog.set_level(logging.DEBUG)

    def run(argv):
        caplog.clear()
        code = main([str(a) for a in argv])
        printed = capsys.readouterr()
        records = [f"{r.name}: {r.getMessage()} {r.exc_text or ''}" for r in caplog.records]
        return code, printed.out, printed.err, "\n".join(records)

    return run


GOOD = ["p1", "2026-01-01", "steps", "8000", "count", "watch", "w1", "Europe/Berlin"]


def changed(**cells):
    return [cells.get(name, cell) for name, cell in zip(FIELDS, GOOD, strict=True)]


CSV_ROWS = {
    "a decimal comma": [changed(value="987654,321")],
    "a unit in the value": [changed(value=f"{CANARY} steps")],
    "a negative value": [changed(value=f"-{CANARY}")],
    "a value in the unit column": [changed(unit=CANARY)],
    "a value in the metric column": [changed(metric=CANARY)],
    "a value in the day column": [changed(day=CANARY)],
    "a value in the time zone column": [changed(timezone=CANARY)],
    "a missing cell, so the value shifts left": [
        ["p1", "2026-01-02", CANARY, "count", "watch", "w1", "Europe/Berlin"]
    ],
    "the same day twice": [
        changed(person_id=f"person-{CANARY}", value=CANARY),
        changed(person_id=f"person-{CANARY}", value=CANARY),
    ],
}

JSON_RECORDS = {
    "a number as text with a comma": {"value": "987654,321"},
    "a list as the value": {"value": [float(CANARY)]},
    "an object as the value": {"value": {"amount": float(CANARY)}},
    "a number as the day": {"day": float(CANARY)},
    "a value with no unit": {"unit": None, "value": float(CANARY)},
}

COMMANDS = {
    "check": [],
    "baseline": ["--metric", "steps"],
    "findings": [],
    "advise": [],
    "report": ["--out", "page.html"],
}


def data_file(tmp_path: Path, name: str) -> Path:
    if name in CSV_ROWS:
        path = tmp_path / "daily.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(FIELDS)
            writer.writerow(GOOD)
            writer.writerows(CSV_ROWS[name])
        return path
    record = dict(zip(FIELDS, GOOD, strict=True)) | JSON_RECORDS[name]
    if record["unit"] is None:
        del record["unit"]
    path = tmp_path / "daily.json"
    path.write_text(json.dumps({"schema": SCHEMA, "observations": [record]}), encoding="utf-8")
    return path


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("broken", [*CSV_ROWS, *JSON_RECORDS])
def test_bad_data_is_named_by_place_not_by_content(tmp_path, diagnostics, command, broken):
    path = data_file(tmp_path, broken)
    argv = [command, path, *COMMANDS[command]]
    if command == "report":
        argv[-1] = tmp_path / "page.html"
    code, out, err, logs = diagnostics(argv)
    assert code == 2
    assert f"bodybaseline: {path}" in err  # the file, and the line or record, are named
    assert not leaks(err) and not leaks(out) and not leaks(logs), err


@pytest.fixture(scope="module")
def ill(tmp_path_factory):
    """A synthetic person on the last day of an illness, when there is a finding to advise on,
    and the consent that lets a model be asked."""
    result = demo.run(tmp_path_factory.mktemp("demo"))
    return result.data, result.advice.as_of, ["--consent", result.consent]


def fake_claude(directory: Path, stdout: str, stderr: str = "", code: int = 0) -> Path:
    """A `claude` command that ignores its input and answers with what it is given."""
    bin_dir = directory / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "sys.stdin.read()\n"
        f"sys.stdout.write({stdout!r})\n"
        f"sys.stderr.write({stderr!r})\n"
        f"sys.exit({code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bin_dir


ERROR_ENVELOPE = {"is_error": True, "subtype": "success", "result": f"API Error: {CANARY} bpm"}

CLI_FAILURES = {
    "a non-zero exit with the value on stderr": ("", f"resting heart rate {CANARY}", 1),
    "an error envelope that quotes the value": (json.dumps(ERROR_ENVELOPE), "", 0),
    "text instead of JSON": (f"Your resting heart rate is {CANARY} bpm.", "", 0),
    "JSON of another shape": (json.dumps([CANARY]), "", 0),
}


@pytest.mark.parametrize("failure", CLI_FAILURES)
@pytest.mark.parametrize("command", ["advise", "report"])
def test_a_failing_claude_cli_leaves_no_value_behind(
    tmp_path, monkeypatch, diagnostics, ill, failure, command
):
    data, as_of, consent = ill
    stdout, stderr, code = CLI_FAILURES[failure]
    monkeypatch.setenv("PATH", f"{fake_claude(tmp_path, stdout, stderr, code)}:/usr/bin:/bin")
    written = tmp_path / ("advice.json" if command == "advise" else "page.html")
    target = ["--json", written] if command == "advise" else ["--out", written]
    argv = [command, data, "--as-of", as_of, "--backend", "claude-cli", *consent, *target]
    exit_code, out, err, logs = diagnostics(argv)
    assert exit_code == 0  # the person still gets the fixed fallback text
    assert "fallback" in out
    assert "model call failed" in (out if command == "advise" else written.read_text("utf-8"))
    for text in (out, err, logs, written.read_text(encoding="utf-8")):
        assert not leaks(text)


class ApiStub(BaseHTTPRequestHandler):
    """An API that fails, and quotes the value in its error message."""

    status = 529
    kind = "overloaded_error"

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers["Content-Length"]))
        error = {"type": self.kind, "message": f"cannot use {CANARY} here"}
        payload = json.dumps({"type": "error", "error": error}).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("x-should-retry", "false")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.mark.parametrize(
    ("status", "kind"), [(529, "overloaded_error"), (400, "invalid_request_error")]
)
def test_a_failing_api_leaves_no_value_behind(
    tmp_path, monkeypatch, diagnostics, ill, status, kind
):
    data, as_of, consent = ill
    handler = type("Handler", (ApiStub,), {"status": status, "kind": kind})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.delenv("ANTHROPIC_LOG", raising=False)
    written = tmp_path / "advice.json"
    try:
        argv = ["advise", data, "--as-of", as_of, "--backend", "api", *consent]
        argv += ["--json", written]
        code, out, err, logs = diagnostics(argv)
    finally:
        server.shutdown()
        server.server_close()
    assert code == 0
    note = json.loads(written.read_text(encoding="utf-8"))["note"]
    assert note == f"model call failed: API error {status} ({kind})"
    for text in (out, err, logs, note):
        assert not leaks(text)


def test_a_removed_sentence_is_output_but_the_note_only_says_why(
    tmp_path, monkeypatch, diagnostics, ill
):
    """A sentence the checks remove is shown with the result, value and all, because a reviewer
    needs to see what the model wrote. The note, which a product may log, says only why."""
    data, as_of, consent = ill
    answer = {"sentences": [{"text": f"Rest, your heart rate is {CANARY}.", "finding_ids": []}]}
    envelope = {"is_error": False, "structured_output": answer, "usage": {}}
    monkeypatch.setenv("PATH", f"{fake_claude(tmp_path, json.dumps(envelope))}:/usr/bin:/bin")
    written = tmp_path / "advice.json"
    argv = ["advise", data, "--as-of", as_of, "--backend", "claude-cli", *consent]
    argv += ["--json", written]
    code, out, err, logs = diagnostics(argv)
    payload = json.loads(written.read_text(encoding="utf-8"))
    assert code == 0 and payload["kind"] == "fallback"
    assert leaks(out) and leaks(json.dumps(payload["dropped"]))
    assert payload["note"] == "no sentence passed the checks"
    assert not leaks(err) and not leaks(logs)


def open_wearables(rows: dict[str, list], status: int = 200):
    """A fake Open Wearables API: the rows of each summary endpoint, or an error that quotes the
    value."""

    def get(url, headers):
        if status != 200:
            return status, json.dumps({"detail": f"bad value {CANARY}"}).encode()
        kind = url.split("?")[0].rsplit("/", 1)[-1]
        page = {"data": rows.get(kind, []), "pagination": {"has_more": False}}
        return 200, json.dumps(page).encode()

    return get


def recovery(**fields):
    return {"date": "2026-03-01", "source": {"provider": "whoop"}} | fields


OW_FAILURES = {
    "a server error that quotes the value": ({}, 500),
    "a refused key, with the value in the body": ({}, 401),
    "a value as text": ({"recovery": [recovery(resting_heart_rate_bpm="987654,321")]}, 200),
    "a negative value": ({"recovery": [recovery(resting_heart_rate_bpm=-float(CANARY))]}, 200),
    "a value as the date": ({"recovery": [recovery(date=CANARY, resting_heart_rate_bpm=52)]}, 200),
    "a value as the time zone": (
        {"sleep": [{"date": "2026-03-01", "zone_offset": CANARY}]},
        200,
    ),
}


@pytest.mark.parametrize("failure", OW_FAILURES)
def test_a_failing_open_wearables_read_leaves_no_value_behind(
    tmp_path, monkeypatch, diagnostics, failure
):
    rows, status = OW_FAILURES[failure]
    monkeypatch.setattr(ow, "urllib_transport", lambda timeout_s=30.0: open_wearables(rows, status))
    monkeypatch.setenv(ow.KEY_VARIABLE, "sk-test")
    argv = ["fetch", "--url", "http://ow.local", "--user", "u1", "--from", "2026-03-01"]
    argv += ["--to", "2026-03-02", "--out", tmp_path / "daily.csv"]
    code, out, err, logs = diagnostics(argv)
    assert code == 2 and err.startswith("bodybaseline: ")
    assert not leaks(err) and not leaks(out) and not leaks(logs), err
    assert "sk-test" not in err


def test_bodybaseline_writes_no_logs():
    """The data map says bodybaseline logs nothing; this keeps it true."""
    package = Path(bodybaseline.__file__).parent
    for module in package.rglob("*.py"):
        source = module.read_text(encoding="utf-8")
        assert "import logging" not in source and "from logging" not in source, module
