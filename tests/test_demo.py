import json
import shlex

from bodybaseline.cli import main


def test_demo_runs_everything_offline(tmp_path, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda uri: opened.append(uri) or True)
    folder = tmp_path / "demo"
    assert main(["demo", "--out", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "2 in the last 14 days: steps_low@2026-02-21, recovery_strain@2026-02-23" in out
    assert "the checks kept 4 of 4 sentences" in out and "note:" not in out
    assert "(opened in your browser)" in out and opened == [(folder / "report.html").as_uri()]
    for name in ("daily.csv", "truth.json", "advice-demo.jsonl", "advice.json", "report.html"):
        assert (folder / name).exists()
    payload = json.loads((folder / "advice.json").read_text())
    assert payload["kind"] == "advice" and len(payload["sentences"]) == 4
    assert "Advice written from 2 findings" in (folder / "report.html").read_text()

    # The commands it prints work as written.
    by_hand = [line.split(maxsplit=1)[1] for line in out.splitlines() if "  bodybaseline " in line]
    assert len(by_hand) == 3
    monkeypatch.chdir(tmp_path.parent)
    for command in by_hand:
        assert main(shlex.split(command)) == 0
    assert "advice as of 2026-02-25: advice" in capsys.readouterr().out


def test_demo_can_leave_the_browser_closed(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("webbrowser.open", lambda uri: (_ for _ in ()).throw(AssertionError))
    assert main(["demo", "--out", str(tmp_path / "d"), "--no-open"]) == 0
    assert "opened in your browser" not in capsys.readouterr().out
