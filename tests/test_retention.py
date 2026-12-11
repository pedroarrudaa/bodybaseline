"""`bodybaseline prune`: only what is about an earlier day goes, every file is read again, and the
receipt says what was done without a health value in it."""

import contextlib
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from bodybaseline import daily, erase, openwearables, retention
from bodybaseline.advice import PAYLOAD_SCHEMA
from bodybaseline.cli import main
from bodybaseline.findings import FINDINGS_SCHEMA
from bodybaseline.synth import generate_person, write_cohort

CANARY = "987654.321"
OLD_DAY = "2025-12-01"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def store(tmp_path):
    """Two synthetic people over 60 days, with their consent, truth, findings, advice and
    report. The first person also has an old reading with a marker value, to show that it never
    reaches the receipt or what the command prints."""
    people = [generate_person(p, seed=7, days=60, scenarios=[]) for p in ("p001", "p002")]
    folder = tmp_path / "store"
    data, _ = write_cohort(people, folder, seed=7)
    with data.open("a", newline="", encoding="utf-8") as handle:
        row = ["p001", OLD_DAY, "steps", CANARY, "count", "synthetic", "w", "UTC"]
        csv.writer(handle).writerow(row)
    last = max(o.day for o in people[0].observations)
    assert run(["findings", data, "--json", folder / "findings.json"])[0] == 0
    common = [data, "--person", "p001", "--as-of", last]
    assert run(["advise", *common, "--json", folder / "advice.json"])[0] == 0
    assert run(["report", *common, "--out", folder / "report.html"])[0] == 0
    return folder, last


def days_in(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [row["day"] for row in csv.DictReader(handle)]


def test_only_what_is_about_an_earlier_day_goes(store, tmp_path):
    folder, last = store
    first = last - timedelta(days=29)
    data = folder / "daily.csv"
    recent = [
        line for line in data.read_text().splitlines()[1:] if line.split(",")[1] >= str(first)
    ]
    kept = {name: sha(folder / name) for name in ("consent.json", "truth.json")}
    receipt = tmp_path / "pruning.json"

    argv = ["prune", folder, "--keep-days", 30, "--today", last, "--receipt", receipt]
    code, out, err = run(argv)
    assert code == 0, out + err
    assert f"anything about a day before {first} goes" in out and "complete: yes" in out

    assert min(days_in(data)) == str(first)
    assert data.read_text().splitlines()[1:] == recent  # the rows kept are as they were
    assert not (folder / "report.html").exists()  # it showed the whole history
    assert {name: sha(folder / name) for name in kept} == kept

    document = json.loads(receipt.read_text())
    assert document["schema"] == retention.SCHEMA and document["complete"] is True
    assert document["first_day_kept"] == str(first) and document["keep_days"] == 30
    assert CANARY not in receipt.read_text() and CANARY not in out
    assert OLD_DAY not in receipt.read_text()  # nor when anyone's data began
    dated = [f for f in document["files"] if "older_left" in f]
    assert dated and all(f["older_left"] == 0 and f["undated_left"] == 0 for f in dated)


def test_the_report_says_where_its_data_starts(store):
    folder, _ = store
    assert erase._meta(folder / "report.html")["bodybaseline-data-from"] == OLD_DAY


def advice_file(path: Path, *days: str) -> Path:
    finding = {"start": days[0], "evidence": [{"day": d} for d in days]}
    document = {"schema": PAYLOAD_SCHEMA, "person_id": "p001", "as_of": days[-1]}
    path.write_text(json.dumps(document | {"findings": [finding]}))
    return path


def report_file(path: Path, data_from: str | None) -> Path:
    meta = f'<meta name="bodybaseline-data-from" content="{data_from}">' if data_from else ""
    path.write_text(f'<html><head><meta name="generator" content="bodybaseline">{meta}</head>')
    return path


def test_a_picture_that_reaches_an_earlier_day_is_deleted_whole(tmp_path):
    old = advice_file(tmp_path / "old.json", "2026-02-27", "2026-03-02")
    new = advice_file(tmp_path / "new.json", "2026-03-02", "2026-03-04")
    findings = tmp_path / "findings.json"
    people = [{"person_id": "p002", "findings": [{"start": "2026-02-01", "evidence": []}]}]
    findings.write_text(json.dumps({"schema": FINDINGS_SCHEMA, "people": people}))
    old_report = report_file(tmp_path / "old.html", "2026-02-01")
    new_report = report_file(tmp_path / "new.html", "2026-03-01")

    done = retention.prune([tmp_path], keep_days=5, today=date(2026, 3, 5))
    assert done.first_kept == date(2026, 3, 1) and done.complete
    assert not old.exists() and not findings.exists() and not old_report.exists()
    assert new.exists() and new_report.exists()


def test_a_report_that_does_not_say_where_its_data_starts_cannot_be_dated(tmp_path):
    report = report_file(tmp_path / "report.html", None)
    code, out, _ = run(["prune", report, "--keep-days", 5, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "cannot be dated" in out and report.exists()


def test_a_recording_has_no_date_and_keeps_the_pruning_incomplete(tmp_path):
    recording = tmp_path / "rec.jsonl"
    recording.write_text(json.dumps({"key": "0" * 64, "model": "m", "text": "{}"}) + "\n")
    before = recording.read_text()
    code, out, _ = run(["prune", recording, "--keep-days", 5, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "1 row with no date" in out
    assert "1 file holds records that cannot be dated, which could be older" in out
    assert recording.read_text() == before


def test_the_users_file_has_no_day_and_is_kept(tmp_path):
    users = tmp_path / "users.json"
    entries = [{"user_id": "u-1", "person_id": "p001"}]
    users.write_text(json.dumps({"schema": openwearables.USERS_SCHEMA, "users": entries}))
    before = sha(users)
    done = retention.prune([users], keep_days=7, today=date(2026, 3, 5))
    assert done.complete and sha(users) == before
    code, out, _ = run(["prune", users, "--keep-days", 7, "--receipt", tmp_path / "r.json"])
    assert code == 0 and "kept: which Open Wearables user is which person" in out


def test_a_day_that_cannot_be_read_is_kept_and_named(tmp_path):
    data = tmp_path / "daily.csv"
    data.write_text(
        ",".join(daily.FIELDS) + "\n"
        "p001,2026-01-01,steps,5000,count,s,w,UTC\n"
        "p001,soon,steps,5000,count,s,w,UTC\n"
        "p001,2026-03-05,steps,5000,count,s,w,UTC\n"
    )
    argv = ["prune", data, "--keep-days", 5, "--today", "2026-03-05", "--receipt", tmp_path / "r"]
    code, out, _ = run(argv)
    assert code == 1 and "1 row removed; 1 with a day that cannot be read" in out
    assert days_in(data) == ["soon", "2026-03-05"]


def test_json_daily_data_too(tmp_path):
    path = tmp_path / "daily.json"
    daily.write(generate_person("p001", seed=7, days=20, scenarios=[]).observations, path)
    last = max(o.day for o in daily.read(path))
    done = retention.prune([path], keep_days=7, today=last)
    assert done.complete and min(o.day for o in daily.read(path)) == last - timedelta(days=6)


def test_a_dry_run_changes_nothing(store):
    folder, last = store
    before = {p: sha(p) for p in erase.files([folder])}
    code, out, _ = run(["prune", folder, "--keep-days", 30, "--today", last, "--dry-run"])
    assert code == 0 and "nothing was changed" in out and "rows would be removed" in out
    assert {p: sha(p) for p in erase.files([folder])} == before


def test_a_receipt_and_at_least_one_day_are_needed(store, tmp_path):
    folder, _ = store
    code, _, err = run(["prune", folder, "--keep-days", 30])
    assert code == 2 and "--receipt is needed" in err
    code, _, err = run(["prune", folder, "--keep-days", 0, "--receipt", tmp_path / "r.json"])
    assert code == 2 and "--keep-days must be 1 or more" in err


def test_a_failed_write_leaves_the_old_file(store, monkeypatch):
    folder, last = store
    data = folder / "daily.csv"
    before = sha(data)

    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(erase.os, "replace", broken)
    done = retention.prune([data], keep_days=30, today=last)
    (item,) = done.items
    assert item.error == "could not be changed (OSError)" and not done.complete
    assert sha(data) == before and not list(folder.glob(".*writing*"))


def test_each_command_keeps_the_others_receipt(store, tmp_path):
    folder, last = store
    pruned = folder / "pruning.json"
    assert run(["prune", folder, "--keep-days", 30, "--today", last, "--receipt", pruned])[0] == 0
    kept = sha(pruned)
    code, out, _ = run(["erase", "p001", folder, "--receipt", folder / "erasure.json"])
    assert code == 0 and "kept: a receipt" in out and sha(pruned) == kept
    erased = sha(folder / "erasure.json")
    argv = ["prune", folder, "--keep-days", 7, "--today", last, "--receipt", tmp_path / "r.json"]
    code, out, _ = run(argv)
    assert code == 0 and sha(folder / "erasure.json") == erased and sha(pruned) == kept
