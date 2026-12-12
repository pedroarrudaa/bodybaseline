"""Check a release tag against the project before anything is built, and write the notes.

    python scripts/release.py v0.1.0 --notes notes.md

A tag vX.Y.Z needs version X.Y.Z in pyproject.toml and a section "## [X.Y.Z] - YYYY-MM-DD" in
CHANGELOG.md, whose text becomes the release notes. A pre-release tag (vX.Y.Za1, b1 or rc1) needs
its version in pyproject.toml too, and its notes are the "Unreleased" section, so that a
pre-release can be tried without dating a section. Standard library only, so that it runs before
anything is installed. Under GitHub Actions it also writes `version` and `prerelease` as outputs
of its step.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TAG = re.compile(r"v(?P<version>\d+\.\d+\.\d+(?P<pre>(?:a|b|rc)\d+)?)")
UNRELEASED = "Unreleased"


class ReleaseError(ValueError):
    """The tag, pyproject.toml and CHANGELOG.md do not agree. The message says how."""


@dataclass(frozen=True)
class Release:
    tag: str
    version: str
    prerelease: bool
    section: str
    notes: str


def section(changelog: str, name: str) -> tuple[str, str]:
    """What follows the heading `## [name]` on its line, and the text up to the next `## `."""
    heading = re.search(rf"^## \[{re.escape(name)}\](.*)$", changelog, re.MULTILINE)
    if heading is None:
        raise ReleaseError(f"CHANGELOG.md has no section [{name}]")
    rest = changelog[heading.end() :]
    following = re.search(r"^## ", rest, re.MULTILINE)
    text = rest[: following.start()] if following else rest
    return heading.group(1).strip(), text.strip()


def check(tag: str, root: Path = ROOT) -> Release:
    """The release a tag makes, or a ReleaseError naming the first thing that does not match."""
    found = TAG.fullmatch(tag)
    if found is None:
        raise ReleaseError(f"{tag!r} is not a release tag: vX.Y.Z, or vX.Y.Z then a1, b1 or rc1")
    version, prerelease = found["version"], found["pre"] is not None
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    declared = pyproject["project"]["version"]
    if declared != version:
        raise ReleaseError(f"the tag is {tag}, but pyproject.toml has version {declared}")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    name = UNRELEASED if prerelease else version
    after, notes = section(changelog, name)
    if not prerelease:
        dated = re.fullmatch(r"- (\d{4}-\d{2}-\d{2})", after)
        if dated is None:
            raise ReleaseError(f"the section needs its date: ## [{version}] - YYYY-MM-DD")
        try:
            date.fromisoformat(dated[1])
        except ValueError:
            raise ReleaseError(f"the section [{version}] has no real date: {dated[1]}") from None
    if not notes:
        raise ReleaseError(f"the section [{name}] of CHANGELOG.md is empty")
    return Release(tag, version, prerelease, name, notes + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", help="the tag, such as v0.1.0 or v0.1.0rc1")
    parser.add_argument("--notes", help="write the release notes to this file")
    parser.add_argument("--root", type=Path, default=ROOT, help="the project folder")
    args = parser.parse_args(argv)
    try:
        release = check(args.tag, args.root)
    except ReleaseError as exc:
        print(f"release: {exc}", file=sys.stderr)
        return 1
    kind = "a pre-release" if release.prerelease else "a release"
    lines = release.notes.count("\n")
    print(f"{release.tag}: {kind} of version {release.version}")
    print(f"notes: the section [{release.section}] of CHANGELOG.md, {lines} lines")
    if args.notes:
        Path(args.notes).write_text(release.notes, encoding="utf-8")
        print(f"wrote {args.notes}")
    if outputs := os.environ.get("GITHUB_OUTPUT"):
        with open(outputs, "a", encoding="utf-8") as out:
            out.write(f"version={release.version}\n")
            out.write(f"prerelease={'true' if release.prerelease else 'false'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
