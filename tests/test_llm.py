import json
import os
import re
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import anthropic
import pytest

from bodybaseline.llm import (
    AnthropicBackend,
    BackendError,
    ClaudeCliBackend,
    Completion,
    RecordingBackend,
    ReplayBackend,
    Subjects,
    subjects_path,
)

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
ANSWER = json.dumps({"answer": "42"})


class Scripted:
    model = "scripted"

    def complete(self, system, prompt, schema):
        return Completion(ANSWER, input_tokens=10, output_tokens=5, seconds=0.1)


def test_record_then_replay(tmp_path):
    path = tmp_path / "rec.jsonl"
    first = RecordingBackend(Scripted(), path).complete("system", "prompt", SCHEMA)
    replay = ReplayBackend(path, model="scripted")
    assert replay.complete("system", "prompt", SCHEMA) == first
    with pytest.raises(BackendError):
        replay.complete("system", "another prompt", SCHEMA)


def test_a_recording_names_people_only_by_a_random_mark_kept_apart(tmp_path):
    path = tmp_path / "rec.jsonl"
    backend = RecordingBackend(Scripted(), path)
    for person in ("p001", "p002", "p001"):
        backend.for_person(person).complete("system", f"prompt for {person}", SCHEMA)
    backend.complete("system", "nobody's", SCHEMA)  # a call with no person: no mark

    marks = [json.loads(line).get("subject") for line in path.read_text().splitlines()]
    assert marks[0] == marks[2] != marks[1] and marks[3] is None
    assert all(re.fullmatch(r"[0-9a-f]{32}", mark) for mark in marks[:3])
    assert "p00" not in path.read_text()  # the recording alone does not say whose rows these are

    subjects = subjects_path(path)
    assert subjects == tmp_path / "rec.subjects.json"
    assert Subjects(subjects).read() == {"p001": marks[0], "p002": marks[1]}
    assert stat.S_IMODE(os.stat(subjects).st_mode) == 0o600
    assert not list(tmp_path.glob(".*writing"))

    # Random, not derived from the id: another recording gives the same person another mark.
    RecordingBackend(Scripted(), tmp_path / "b.jsonl").for_person("p001").complete("s", "p", SCHEMA)
    assert Subjects(tmp_path / "b.subjects.json").read()["p001"] != marks[0]

    # Replay reads the rows as before; the mark plays no part in finding an answer.
    replay = ReplayBackend(path, model="scripted")
    assert replay.complete("system", "prompt for p002", SCHEMA).text == ANSWER


def test_no_call_is_made_when_the_map_cannot_be_read(tmp_path):
    calls = []

    class Counting(Scripted):
        def complete(self, system, prompt, schema):
            calls.append(prompt)
            return super().complete(system, prompt, schema)

    path = tmp_path / "rec.jsonl"
    subjects_path(path).write_text("{not json")
    with pytest.raises(ValueError):
        RecordingBackend(Counting(), path).for_person("p001").complete("system", "p", SCHEMA)
    assert calls == [] and not path.exists()


def test_anthropic_backend_request_shape():
    """Run the real SDK against a local stub: checks the exact request, spends nothing."""
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["path"] = self.path
            seen["beta"] = self.headers.get("anthropic-beta", "")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": ANSWER}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 321, "output_tokens": 123},
            }
            payload = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    client = anthropic.Anthropic(
        api_key="test-key", base_url=f"http://127.0.0.1:{server.server_address[1]}", max_retries=0
    )
    result = AnthropicBackend(client=client).complete("system", "prompt", SCHEMA)
    thread.join(timeout=5)
    server.server_close()

    body = seen["body"]
    assert seen["path"].startswith("/v1/messages")
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert "thinking" not in body and "temperature" not in body
    assert result.text == ANSWER and result.input_tokens == 321


def test_replay_picks_the_only_recorded_model(tmp_path):
    path = tmp_path / "rec.jsonl"
    RecordingBackend(Scripted(), path).complete("system", "prompt", SCHEMA)
    assert ReplayBackend(path).model == "scripted"

    class Other(Scripted):
        model = "other"

    RecordingBackend(Other(), path).complete("system", "prompt", SCHEMA)
    with pytest.raises(BackendError, match="choose a model"):
        ReplayBackend(path)
    assert ReplayBackend(path, model="other").model == "other"


def test_a_replay_with_a_live_backend_asks_only_what_is_missing(tmp_path):
    path = tmp_path / "rec.jsonl"
    RecordingBackend(Scripted(), path).complete("system", "old prompt", SCHEMA)
    calls = []

    class Counting(Scripted):
        def complete(self, system, prompt, schema):
            calls.append(prompt)
            return super().complete(system, prompt, schema)

    live = RecordingBackend(Counting(), path)
    completing = ReplayBackend(path, "scripted", live).for_person("p001")
    completing.complete("system", "old prompt", SCHEMA)
    completing.complete("system", "new prompt", SCHEMA)
    assert calls == ["new prompt"]
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 2 and "subject" in rows[1]  # the live call knew whose it was
    assert ReplayBackend(path).complete("system", "new prompt", SCHEMA).text == ANSWER
    with pytest.raises(BackendError, match="the recording is scripted"):
        ReplayBackend(path, "scripted", type("Other", (Scripted,), {"model": "other"})())


def test_claude_cli_runs_in_an_empty_folder_so_no_claude_md_is_read(tmp_path, monkeypatch):
    """From a project folder, `claude -p` adds the project's CLAUDE.md and memory to what the
    model reads. Each call runs in a new, empty folder instead."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "sys.stdin.read()\n"
        "seen = {'cwd': os.getcwd(), 'files': os.listdir('.')}\n"
        "print(json.dumps({'is_error': False, 'structured_output': seen, 'usage': {}}))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    project = tmp_path / "project"
    project.mkdir()
    (project / "CLAUDE.md").write_text("Reply in Portuguese.", encoding="utf-8")
    monkeypatch.chdir(project)
    first = json.loads(ClaudeCliBackend().complete("system", "prompt", {}).text)
    second = json.loads(ClaudeCliBackend().complete("system", "prompt", {}).text)
    assert first["files"] == [] and second["files"] == []
    assert Path(first["cwd"]).resolve() != project.resolve()
    assert first["cwd"] != second["cwd"] and not Path(first["cwd"]).exists()
