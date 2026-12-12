import json
import tomllib
from datetime import date
from pathlib import Path

import pytest

from bodybaseline.cli import main
from bodybaseline.daily import Metric, Observation, write


def test_check_summarises_a_file(tmp_path, capsys):
    path = tmp_path / "daily.csv"
    common = {"person_id": "p1", "source": "synthetic", "timezone": "UTC"}
    write(
        [
            Observation(
                day=date(2026, 1, 1), metric=Metric.STEPS, value=7000, device="a", **common
            ),
            Observation(
                day=date(2026, 1, 4), metric=Metric.STEPS, value=9000, device="b", **common
            ),
            Observation(
                day=date(2026, 1, 4),
                metric=Metric.RESTING_HEART_RATE,
                value=0,
                device="b",
                **common,
            ),
        ],
        path,
    )
    assert main(["check", str(path)]) == 0
    out = capsys.readouterr().out
    assert "1 people, 3 values, 2026-01-01 to 2026-01-04" in out
    assert "steps" in out and "2 of    4 days  missing   2" in out and "devices 2" in out
    assert "implausible  1" in out


def test_synth_writes_data_and_truth(tmp_path, capsys):
    out = tmp_path / "cohort"
    assert main(["synth", "--people", "3", "--days", "90", "--out", str(out)]) == 0
    assert (out / "daily.csv").exists() and (out / "truth.json").exists()
    assert "3 synthetic people, 90 days, seed 7" in capsys.readouterr().out


def test_synth_with_a_forced_scenario(tmp_path, capsys):
    out = tmp_path / "one"
    args = ["synth", "--people", "2", "--scenario", "travel", "--out", str(out)]
    assert main(args) == 0
    assert "travel                          2" in capsys.readouterr().out


def test_baseline_shows_one_person(tmp_path, capsys):
    out = tmp_path / "one"
    main(["synth", "--people", "1", "--days", "60", "--out", str(out)])
    capsys.readouterr()
    args = ["baseline", str(out / "daily.csv"), "--metric", "resting_heart_rate", "--last", "5"]
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "p001, resting heart rate: 5 days with data" in text
    assert "scored" in text and "bpm" in text


def test_findings_prints_and_writes_json(tmp_path, capsys):
    out = tmp_path / "ill"
    main(["synth", "--people", "1", "--scenario", "illness_onset", "--out", str(out)])
    capsys.readouterr()
    report = tmp_path / "findings.json"
    args = ["findings", str(out / "daily.csv"), "--evidence", "--json", str(report)]
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "1 people" in text and "recovery_strain@" in text and "spreads" in text
    document = json.loads(report.read_text())
    assert document["rules"]["version"] == 2
    (person,) = document["people"]
    assert person["findings"] and all(f["evidence"] for f in person["findings"])


def test_baseline_needs_a_person_when_there_are_several(tmp_path, capsys):
    out = tmp_path / "two"
    main(["synth", "--people", "2", "--days", "30", "--out", str(out)])
    assert main(["baseline", str(out / "daily.csv"), "--metric", "steps"]) == 2
    assert "choose one with --person" in capsys.readouterr().err


def test_check_reports_bad_data(tmp_path, capsys):
    path = tmp_path / "daily.csv"
    path.write_text("person_id,day\n")
    assert main(["check", str(path)]) == 2
    assert "missing columns" in capsys.readouterr().err


SHIPPED = Path(__file__).resolve().parent.parent / "bodybaseline" / "rules"


def test_rules_copies_the_shipped_files_to_own(tmp_path, capsys):
    folder = tmp_path / "product" / "rules"
    assert main(["rules", "--out", str(folder)]) == 0
    for name in ("default.toml", "safety.toml"):
        assert (folder / name).read_bytes() == (SHIPPED / name).read_bytes()
    out = capsys.readouterr().out
    assert f"wrote {folder / 'safety.toml'}: safety rules, version 1" in out
    assert "WARNING: 4 of 4 red-flag thresholds are placeholders" in out
    assert out.endswith(f"--rules {folder / 'default.toml'} --safety {folder / 'safety.toml'}\n")

    assert main(["safety", "--safety", str(folder / "safety.toml")]) == 0
    assert f"Safety rules: {folder / 'safety.toml'}, version 1" in capsys.readouterr().out


def test_rules_writes_nothing_over_a_file_that_is_there(tmp_path, capsys):
    (tmp_path / "safety.toml").write_text("# signed off by our professional\n")
    assert main(["rules", "--out", str(tmp_path)]) == 2
    assert "safety.toml already there; nothing was written" in capsys.readouterr().err
    assert (tmp_path / "safety.toml").read_text() == "# signed off by our professional\n"
    assert not (tmp_path / "default.toml").exists()


def test_a_safety_file_set_and_signed_off_has_no_warning(tmp_path, capsys):
    main(["rules", "--out", str(tmp_path)])
    path = tmp_path / "safety.toml"
    text = path.read_text(encoding="utf-8")
    text = text.replace('source = "placeholder"', 'source = "set by Dr. Example, 2027-01-10"')
    text = text.replace('owner = "unassigned"', 'owner = "Dr. Example"')
    path.write_text(text.replace('reviewed_on = ""', 'reviewed_on = "2027-01-10"'), "utf-8")
    capsys.readouterr()
    assert main(["safety", "--safety", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Owner: Dr. Example; reviewed: 2027-01-10" in out
    assert "WARNING" not in out and "PLACEHOLDER" not in out


def test_the_version_is_the_one_in_pyproject(capsys):
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    version = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    with pytest.raises(SystemExit) as done:
        main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out == f"bodybaseline {version}\n"
