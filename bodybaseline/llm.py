"""Calls to Claude: the Messages API, the Claude Code CLI, or recorded answers for offline runs."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

DEFAULT_MODEL = "claude-opus-5-5"
# The Claude Code CLI does not accept the 5.5 id, so `claude -p` runs on this one.
CLI_MODEL = "claude-opus-5"


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


class Backend(Protocol):
    """A way to ask a model. A backend that keeps records may also have `for_person(person_id)`,
    which returns the same backend told whose call it is; `advise` uses it when it is there."""

    model: str

    def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> Completion: ...


class BackendError(RuntimeError):
    """A model call that failed. The message says how (a status, an exit code, a kind of error)
    but never carries text that came back from the model, the API or the CLI: that text can
    repeat the prompt, and the prompt holds health values."""


class AnthropicBackend:
    """The Messages API with structured output, so the reply is always schema-valid JSON."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium", client: Any = None):
        import anthropic

        self.model = model
        self.effort = effort
        self._client = client or anthropic.Anthropic()
        self._anthropic = anthropic

    def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> Completion:
        started = time.perf_counter()
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                # A request declined by a safety classifier is retried on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except self._anthropic.APIConnectionError as exc:
            raise BackendError(f"network error ({type(exc).__name__})") from None
        except self._anthropic.APIStatusError as exc:
            kind = getattr(exc, "type", None) or "no error type given"
            raise BackendError(f"API error {exc.status_code} ({kind})") from None
        if response.stop_reason == "refusal":
            raise BackendError("the request was declined")
        text = next((block.text for block in response.content if block.type == "text"), "")
        return Completion(
            text=text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            seconds=time.perf_counter() - started,
        )


class ClaudeCliBackend:
    """`claude -p` in headless mode: one clean call, no tools, no MCP servers, no session saved.

    Each call runs in a new, empty temporary folder unless `workdir` is given. From a project
    folder the CLI adds the project's CLAUDE.md and memory to what the model reads, so the model
    would see more than the prompt.

    Useful in development on a Claude subscription instead of API credits.
    """

    def __init__(
        self, model: str = CLI_MODEL, timeout_s: float = 300.0, workdir: str | None = None
    ):
        self.model = model
        self.timeout_s = timeout_s
        self.workdir = workdir

    def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> Completion:
        command = [
            "claude",
            "-p",
            "--model",
            self.model,
            "--output-format",
            "json",
            "--system-prompt",
            system,
            "--json-schema",
            json.dumps(schema),
            "--tools",
            "",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="bodybaseline-claude-") as empty:
            run = self._run(command, prompt, self.workdir or empty)
        return self._completion(run, started)

    def _run(self, command: list[str], prompt: str, workdir: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                cwd=workdir,
                check=False,
            )
        except FileNotFoundError:
            raise BackendError("claude -p failed: the claude command was not found") from None
        except subprocess.TimeoutExpired:
            raise BackendError(f"claude -p took more than {self.timeout_s:g} s") from None
        except OSError as exc:
            raise BackendError(f"claude -p failed ({type(exc).__name__})") from None

    def _completion(self, run: subprocess.CompletedProcess, started: float) -> Completion:
        # What the CLI prints is left out of these messages. Run `claude -p` by hand to see it.
        if run.returncode != 0:
            raise BackendError(f"claude -p exited with code {run.returncode}")
        try:
            envelope = json.loads(run.stdout)
        except json.JSONDecodeError:
            raise BackendError("claude -p printed something other than JSON") from None
        if not isinstance(envelope, dict):
            raise BackendError("claude -p printed JSON of an unexpected shape")
        if envelope.get("is_error"):
            subtype = envelope.get("subtype")
            kind = f" ({subtype})" if isinstance(subtype, str) and subtype != "success" else ""
            raise BackendError(f"claude -p reported an error{kind}")
        structured = envelope.get("structured_output")
        text = json.dumps(structured) if structured is not None else envelope.get("result", "")
        usage = envelope.get("usage", {})
        return Completion(
            text=text,
            input_tokens=int(usage.get("input_tokens", 0))
            + int(usage.get("cache_read_input_tokens", 0))
            + int(usage.get("cache_creation_input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            seconds=time.perf_counter() - started,
        )


def prompt_key(model: str, system: str, prompt: str) -> str:
    """How a recording finds an answer again: a SHA-256 of model, system prompt and prompt."""
    return hashlib.sha256(f"{model}\x00{system}\x00{prompt}".encode()).hexdigest()


SUBJECTS_SCHEMA = "bodybaseline.subjects/1"


def subjects_path(recording: str | Path) -> Path:
    """Where a recording keeps its map of marks by default: `NAME.subjects.json` next to it."""
    return Path(recording).with_suffix(".subjects.json")


class Subjects:
    """The random marks that stand for people in a recording, and the only link back to them.

    A mark is 32 random hex characters from `secrets`, with no relation to the person id, so a
    recording read alone does not say whose answers it holds. The map is a separate file,
    created readable by its owner only, and can be kept apart from the recording. Erasing a
    person removes their entry, after which any row of theirs left anywhere has no way back.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def read(self) -> dict[str, str]:
        """person id -> mark."""
        if not self.path.exists():
            return {}
        document = json.loads(self.path.read_text(encoding="utf-8"))
        return {entry["person_id"]: entry["subject"] for entry in document["subjects"]}

    def mark(self, person_id: str) -> str:
        """The person's mark, made the first time it is asked for."""
        marks = self.read()
        if person_id not in marks:
            marks[person_id] = secrets.token_hex(16)
            self._write(marks)
        return marks[person_id]

    def _write(self, marks: dict[str, str]) -> None:
        entries = [{"person_id": p, "subject": s} for p, s in marks.items()]
        text = json.dumps({"schema": SUBJECTS_SCHEMA, "subjects": entries}, indent=1) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.writing")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


class RecordingBackend:
    """Wraps a live backend and appends every exchange to a JSON-lines file.

    A row holds the prompt's key, the model, the answer and its size, never the prompt. When
    `advise` says whose call it is, the row also holds that person's random mark from the
    subjects map (by default next to the recording), so that erasing the person can find their
    rows exactly.
    """

    def __init__(self, inner: Backend, path: str | Path, subjects: str | Path | None = None):
        self.inner = inner
        self.model = inner.model
        self.path = Path(path)
        self.subjects = Subjects(subjects or subjects_path(path))
        self.person_id = ""

    def for_person(self, person_id: str) -> RecordingBackend:
        bound = copy.copy(self)
        bound.person_id = person_id
        return bound

    def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> Completion:
        key = prompt_key(self.model, system, prompt)
        record: dict[str, Any] = {"key": key, "model": self.model}
        if self.person_id:  # before the call: if the map cannot be read, nothing is sent
            record["subject"] = self.subjects.mark(self.person_id)
        completion = self.inner.complete(system, prompt, schema)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({**record, **asdict(completion)}, ensure_ascii=False) + "\n")
        return completion


class ReplayBackend:
    """Answers from a recording, so demos and tests run offline and cost nothing.

    With no model given, the recording must hold answers from a single model, and that one is
    used. With `live` (a backend for the same model, usually a RecordingBackend), a prompt the
    recording does not hold is asked live instead, so a recording can be completed without
    asking again what it already holds.
    """

    def __init__(self, path: str | Path, model: str | None = None, live: Backend | None = None):
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        if model is None:
            models = sorted({row["model"] for row in rows})
            if len(models) != 1:
                raise BackendError(f"{path}: choose a model, the recording has {models or 'none'}")
            model = models[0]
        if live is not None and live.model != model:
            raise BackendError(f"{path}: the recording is {model}, the live backend {live.model}")
        self.model = model
        self.live = live
        self._answers: dict[str, Completion] = {}
        for row in rows:
            if row["model"] == model:
                self._answers[row["key"]] = Completion(
                    row["text"], row["input_tokens"], row["output_tokens"], row["seconds"]
                )

    def for_person(self, person_id: str) -> ReplayBackend:
        """The same replay, with a live backend told whose call it is, if it can be."""
        bound = copy.copy(self)
        if self.live is not None and hasattr(self.live, "for_person"):
            bound.live = self.live.for_person(person_id)
        return bound

    def complete(self, system: str, prompt: str, schema: dict[str, Any]) -> Completion:
        found = self._answers.get(prompt_key(self.model, system, prompt))
        if found is not None:
            return found
        if self.live is not None:
            return self.live.complete(system, prompt, schema)
        raise BackendError("no recorded answer for this prompt; re-record the eval")
