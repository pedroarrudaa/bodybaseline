import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import anthropic
import pytest

from bodybaseline.llm import (
    AnthropicBackend,
    BackendError,
    Completion,
    RecordingBackend,
    ReplayBackend,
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
