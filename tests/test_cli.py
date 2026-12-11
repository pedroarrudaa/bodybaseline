from datetime import date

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
    assert "travel                2" in capsys.readouterr().out


def test_check_reports_bad_data(tmp_path, capsys):
    path = tmp_path / "daily.csv"
    path.write_text("person_id,day\n")
    assert main(["check", str(path)]) == 2
    assert "missing columns" in capsys.readouterr().err
