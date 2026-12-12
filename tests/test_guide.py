"""docs/guide.md works as written.

Commands after a `$` prompt run in order, in one empty folder, with the installed `bodybaseline`
and no keys in the environment, and must print what the guide shows; a line `...` stands for any
lines left out. Commands without a prompt need Open Wearables, a key or minutes of computing, so
the CLI's own parser reads every `bodybaseline` command among them: a renamed command or option
fails here. The JSON files shown are read by the code that reads such files, and every link to a
file in the repository leads to one.
"""

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sysconfig
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from bodybaseline import consent, listen, openwearables
from bodybaseline.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs" / "guide.md"
BLOCK = re.compile(r"^ *```(\w*)\n(.*?)^ *```$", re.DOTALL | re.MULTILINE)
KEYS = ("ANTHROPIC_", "OPEN_WEARABLES_")


def blocks(language: str) -> list[str]:
    found = BLOCK.findall(GUIDE.read_text(encoding="utf-8"))
    return [body for lang, body in found if lang == language]


def logical_lines(text: str) -> Iterator[str]:
    """Lines with their `\\` continuations joined, as a shell reads them."""
    line = ""
    for part in text.splitlines():
        if part.rstrip().endswith("\\"):
            line += part.rstrip()[:-1].strip() + " "
            continue
        yield line + part.strip()
        line = ""


def prompted() -> Iterator[tuple[str, list[str]]]:
    """Each command after a `$` prompt, with the output the guide shows for it."""
    for body in blocks("console"):
        lines = body.splitlines()
        i = 0
        while i < len(lines):
            assert lines[i].startswith("$ "), f"output with no command before it: {lines[i]!r}"
            command = lines[i][2:]
            while command.rstrip().endswith("\\"):
                i += 1
                command = command.rstrip()[:-1].rstrip() + " " + lines[i].strip()
            i += 1
            shown = []
            while i < len(lines) and not lines[i].startswith("$ "):
                shown.append(lines[i])
                i += 1
            yield command, shown


def printed_as_shown(shown: list[str], printed: str) -> bool:
    pattern = "".join(
        r"(?:.*\n)*?" if line.strip() == "..." else re.escape(line.rstrip()) + r"\n"
        for line in shown
    )
    lines = "".join(line.rstrip() + "\n" for line in printed.splitlines())
    return re.fullmatch(pattern, lines) is not None


def test_printed_as_shown_reads_the_ellipsis():
    assert printed_as_shown(["a", "...", "d"], "a\nb\nc\nd\n")
    assert printed_as_shown(["a", "..."], "a\nb\n")
    assert printed_as_shown(["a", "...", "c"], "a\nc\n")
    assert not printed_as_shown(["a", "...", "d"], "a\nb\n")
    assert not printed_as_shown(["a"], "a\nb\n")
    assert not printed_as_shown(["a.c"], "abc\n")


def test_the_commands_with_a_prompt_run_and_print_what_is_shown(tmp_path):
    scripts = Path(sysconfig.get_path("scripts"))
    assert (scripts / "bodybaseline").exists(), "install bodybaseline first: pip install -e ."
    environment = {k: v for k, v in os.environ.items() if not k.startswith(KEYS)}
    environment |= {
        "PATH": f"{scripts}{os.pathsep}{environment.get('PATH', '')}",
        "PYTHONUNBUFFERED": "1",  # stdout and stderr in the order a terminal shows them
        "BROWSER": "true",
    }
    commands = list(prompted())
    assert len(commands) >= 8
    for command, shown in commands:
        done = subprocess.run(
            ["bash", "-c", command],
            cwd=tmp_path,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
        assert done.returncode == 0, f"$ {command}\n{done.stdout}"
        if shown:
            assert printed_as_shown(shown, done.stdout), f"$ {command}\nprinted:\n{done.stdout}"


def without_a_prompt() -> Iterator[list[str]]:
    """Every bodybaseline command in the blocks without a prompt, split into its arguments."""
    for body in blocks("bash"):
        for line in logical_lines(body):
            lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            command: list[str] = []
            for token in [*lexer, ";"]:
                if token in ("|", "||", "&&", ";", "&"):
                    if command and command[0] == "!":
                        command = command[1:]
                    if command and Path(command[0]).name == "bodybaseline":
                        yield command[1:]
                    command = []
                else:
                    command.append(token)


def no_abbreviations(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """argparse takes `--keep` for `--keep-days`; the guide spells every option out, so that a
    new option that shares the prefix cannot change what a copied command means."""
    parser.allow_abbrev = False
    for action in parser._actions:  # noqa: SLF001 - argparse has no public way to the subcommands
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            for command in action.choices.values():
                no_abbreviations(command)
    return parser


def test_the_commands_without_a_prompt_are_ones_bodybaseline_takes():
    parser = no_abbreviations(build_parser())
    commands = list(without_a_prompt())
    assert len(commands) >= 10
    for arguments in commands:
        try:
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                parser.parse_args(arguments)
        except SystemExit as exc:  # --version exits with 0 once it has printed
            assert exc.code == 0, f"bodybaseline {shlex.join(arguments)}"


READERS = {consent.SCHEMA: consent.read, openwearables.USERS_SCHEMA: listen.read_users}


def test_the_files_shown_are_read_as_the_guide_says(tmp_path):
    shown = [json.loads(body) for body in blocks("json")]
    assert {document["schema"] for document in shown} == set(READERS)
    read = {}
    for document in shown:
        path = tmp_path / "shown.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        read[document["schema"]] = READERS[document["schema"]](path)

    events = read[consent.SCHEMA]
    february = datetime.fromisoformat("2027-02-01T08:00:00+01:00")
    assert consent.in_force(events, "p001", february) is not None
    assert consent.in_force(events, "p002", february) is None
    assert read[openwearables.USERS_SCHEMA] == {"OPEN_WEARABLES_USER_ID": "p001"}


def test_every_block_is_run_or_read():
    languages = {lang for lang, _ in BLOCK.findall(GUIDE.read_text(encoding="utf-8"))}
    assert languages == {"console", "bash", "json"}


def slugs(path: Path) -> set[str]:
    """The anchors GitHub gives the headings of a Markdown file."""
    headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-") for h in headings}


@pytest.mark.parametrize("target", re.findall(r"\]\(([^)\s]+)\)", GUIDE.read_text("utf-8")))
def test_links_lead_somewhere(target):
    if re.match(r"https?://", target):
        return
    name, _, anchor = target.partition("#")
    path = (GUIDE.parent / name).resolve() if name else GUIDE
    assert path.is_file(), target
    if anchor:
        assert anchor in slugs(path), target
