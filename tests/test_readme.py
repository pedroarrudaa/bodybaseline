"""The code in the README runs as written."""

import contextlib
import io
import re
import shutil
from pathlib import Path

from bodybaseline.cli import main

ROOT = Path(__file__).resolve().parent.parent


def readme_code(section: str) -> str:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    body = readme.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    (code,) = re.findall(r"```python\n(.*?)```", body, re.DOTALL)
    return code


def test_use_it_from_your_code(tmp_path, monkeypatch):
    demo = tmp_path / "data" / "synthetic" / "demo"
    synth = ["synth", "--people", "1", "--scenario", "illness_onset", "--scenario", "device_swap"]
    with contextlib.redirect_stdout(io.StringIO()):
        assert main([*synth, "--out", str(demo)]) == 0
    recordings = tmp_path / "bodybaseline" / "recordings"
    recordings.mkdir(parents=True)
    shutil.copy(ROOT / "bodybaseline" / "recordings" / "advice-demo.jsonl", recordings)
    monkeypatch.chdir(tmp_path)

    printed = io.StringIO()
    namespace: dict = {}
    with contextlib.redirect_stdout(printed):
        exec(readme_code("Use it from your code"), namespace)  # noqa: S102

    payload = namespace["payload"]
    assert payload["kind"] == "advice", payload["note"]
    assert len(payload["sentences"]) == 4
    cited = {i for s in payload["sentences"] for i in s["finding_ids"]}
    assert cited == {f["id"] for f in payload["findings"]}
    assert all(f["evidence"] for f in payload["findings"])
    assert printed.getvalue().startswith("advice\n['steps_low@2026-02-21'] Your steps were below")


REPO = "https://github.com/pedroarrudaa/bodybaseline/"


def test_links_work_where_the_readme_is_shown():
    """The README is also the package's page on PyPI, where a relative link leads nowhere: every
    link is a full URL or a heading on the page, and every file it names in the repository
    exists."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", readme)
    assert targets
    relative = [t for t in targets if not re.match(r"(https?://|#)", t)]
    assert relative == []
    files = [t for t in targets if re.match(rf"{re.escape(REPO)}(blob|raw)/main/", t)]
    assert files
    for target in files:
        path = re.sub(r"^(blob|raw)/main/", "", target.removeprefix(REPO)).split("#")[0]
        assert (ROOT / path).exists(), target


def test_the_readme_ends_with_use_it_in_your_company():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    last = readme.rsplit("\n## ", 1)[1]
    assert last.startswith("Use it in your company\n")
    assert "](https://github.com/pedroarrudaa)" in last
