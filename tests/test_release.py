"""scripts/release.py lets a tag through only when pyproject.toml and CHANGELOG.md agree with it."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# scripts/ is not a package: load the file, registered first, as dataclasses need its module.
_spec = importlib.util.spec_from_file_location("release_script", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = release
_spec.loader.exec_module(release)

CHANGELOG = """# Changelog

## [Unreleased]

### Added

- Something new.

## [0.1.0] - 2027-01-15

### Added

- The first release.
"""


def project(tmp_path: Path, version: str, changelog: str = CHANGELOG) -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    (tmp_path / "CHANGELOG.md").write_text(changelog)
    return tmp_path


def test_a_release_takes_its_notes_from_its_dated_section(tmp_path):
    done = release.check("v0.1.0", project(tmp_path, "0.1.0"))
    assert (done.version, done.prerelease, done.section) == ("0.1.0", False, "0.1.0")
    assert done.notes == "### Added\n\n- The first release.\n"


def test_a_pre_release_takes_its_notes_from_unreleased(tmp_path):
    done = release.check("v0.2.0rc1", project(tmp_path, "0.2.0rc1"))
    assert (done.version, done.prerelease, done.section) == ("0.2.0rc1", True, "Unreleased")
    assert done.notes == "### Added\n\n- Something new.\n"


@pytest.mark.parametrize("tag", ["0.1.0", "v0.1", "v0.1.0-rc1", "v0.1.0.post1", "release-0.1.0"])
def test_only_release_tags_pass(tmp_path, tag):
    with pytest.raises(release.ReleaseError, match="is not a release tag"):
        release.check(tag, project(tmp_path, "0.1.0"))


def test_the_version_must_be_the_one_in_pyproject(tmp_path):
    with pytest.raises(release.ReleaseError, match="pyproject.toml has version 0.0.9"):
        release.check("v0.1.0", project(tmp_path, "0.0.9"))


@pytest.mark.parametrize(
    ("heading", "problem"),
    [
        ("## [0.1.1] - 2027-01-15", "no section \\[0.1.0\\]"),
        ("## [0.1.0]", "needs its date"),
        ("## [0.1.0] - soon", "needs its date"),
        ("## [0.1.0] - 2027-13-40", "no real date"),
    ],
)
def test_a_release_needs_its_own_dated_section(tmp_path, heading, problem):
    changelog = CHANGELOG.replace("## [0.1.0] - 2027-01-15", heading)
    with pytest.raises(release.ReleaseError, match=problem):
        release.check("v0.1.0", project(tmp_path, "0.1.0", changelog))


def test_empty_notes_stop_the_release(tmp_path):
    changelog = "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2027-01-15\n\n- First.\n"
    with pytest.raises(release.ReleaseError, match=r"section \[Unreleased\] .* is empty"):
        release.check("v0.2.0rc1", project(tmp_path, "0.2.0rc1", changelog))


def test_the_command_writes_the_notes_and_the_step_outputs(tmp_path, monkeypatch, capsys):
    (tmp_path / "project").mkdir()
    root = project(tmp_path / "project", "0.1.0rc1")
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    notes = tmp_path / "notes.md"
    assert release.main(["v0.1.0rc1", "--root", str(root), "--notes", str(notes)]) == 0
    assert notes.read_text() == "### Added\n\n- Something new.\n"
    assert outputs.read_text() == "version=0.1.0rc1\nprerelease=true\n"
    assert capsys.readouterr().out.startswith("v0.1.0rc1: a pre-release of version 0.1.0rc1\n")


def test_the_command_says_what_does_not_match(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    assert release.main(["v0.1.0", "--root", str(project(tmp_path, "0.0.1"))]) == 1
    assert (
        capsys.readouterr().err
        == "release: the tag is v0.1.0, but pyproject.toml has version 0.0.1\n"
    )


def test_the_changelog_links_work_in_release_notes():
    """A section of the changelog becomes the notes of a GitHub release, where a relative link
    resolves against the release's address and leads nowhere."""
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", changelog)
    assert [t for t in targets if not t.startswith("https://")] == []
    repo = "https://github.com/pedroarrudaa/bodybaseline/blob/main/"
    for target in targets:
        if target.startswith(repo):
            assert (ROOT / target.removeprefix(repo).split("#")[0]).exists(), target


def test_this_project_can_make_a_pre_release_of_its_version():
    """The repository itself: its Unreleased section has notes for a pre-release."""
    _, notes = release.section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), "Unreleased")
    assert notes.startswith("### Added")
