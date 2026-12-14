"""`bodybaseline erase`: only the person goes, every file is read again, and the receipt says
what was done without a health value in it."""

import csv
import hashlib
import json
import os
import stat
from datetime import date
from pathlib import Path

import pytest

from bodybaseline import advice, consent, daily, demo, erase, llm, openwearables
from bodybaseline.cli import main
from bodybaseline.daily import FIELDS
from bodybaseline.findings import analyse_person
from bodybaseline.synth import generate_person, write_cohort

CANARY = "987654.321"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv) -> tuple[int, str, str]:
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def store(tmp_path):
    """Two synthetic people in every kind of file bodybaseline writes, except recordings. The
    first person has one more reading, with a marker value, to show it never reaches the receipt
    or what the command prints."""
    people = [generate_person(p, seed=7, scenarios=["illness_onset"]) for p in ("p001", "p002")]
    folder = tmp_path / "store"
    data, truth = write_cohort(people, folder, seed=7)
    with data.open("a", newline="", encoding="utf-8") as handle:
        row = ["p001", "2026-09-01", "steps", CANARY, "count", "synthetic", "w", "UTC"]
        csv.writer(handle).writerow(row)
    as_of = people[0].scenarios[0].end
    assert run(["findings", data, "--json", folder / "findings.json"])[0] == 0
    for person in ("p001", "p002"):
        common = [data, "--person", person, "--as-of", as_of]
        assert run(["advise", *common, "--json", folder / f"advice-{person}.json"])[0] == 0
        assert run(["report", *common, "--out", folder / f"report-{person}.html"])[0] == 0
    return folder


def lines_of(path: Path, person: str) -> list[str]:
    return [line for line in path.read_text().splitlines() if line.startswith(f"{person},")]


def test_only_the_person_goes_and_the_receipt_holds_no_value(store, tmp_path):
    others = {
        "csv": lines_of(store / "daily.csv", "p002"),
        "advice": sha(store / "advice-p002.json"),
        "report": sha(store / "report-p002.html"),
    }
    every_file = {str(p) for p in erase.files([store])}
    receipt = tmp_path / "receipt.json"
    code, out, err = run(["erase", "p001", store, "--receipt", receipt])
    assert code == 0, out + err
    assert "complete: yes" in out and "p001 is in none of the recognised files" in out

    assert lines_of(store / "daily.csv", "p001") == []
    assert lines_of(store / "daily.csv", "p002") == others["csv"]  # unchanged, byte for byte
    assert not (store / "advice-p001.json").exists() and not (store / "report-p001.html").exists()
    assert sha(store / "advice-p002.json") == others["advice"]
    assert sha(store / "report-p002.html") == others["report"]
    for name, key in (("consent.json", "events"), ("truth.json", "people")):
        assert [e["person_id"] for e in json.loads((store / name).read_text())[key]] == ["p002"]
    people = json.loads((store / "findings.json").read_text())["people"]
    assert [p["person_id"] for p in people] == ["p002"]

    document = json.loads(receipt.read_text())
    assert document["schema"] == erase.SCHEMA and document["complete"] is True
    assert {f["path"] for f in document["files"]} == every_file
    assert all(f["person_left"] == 0 for f in document["files"])
    assert CANARY not in receipt.read_text() and CANARY not in out


def test_json_daily_data_too(tmp_path):
    from bodybaseline import daily

    path = tmp_path / "daily.json"
    people = [generate_person(p, seed=7, days=20, scenarios=[]) for p in ("p001", "p002")]
    daily.write([o for p in people for o in p.observations], path)
    done = erase.erase("p001", [path], *_rules(), dry_run=False)
    assert done.complete
    assert {o.person_id for o in daily.read(path)} == {"p002"}


def test_the_users_file_loses_only_the_person(tmp_path):
    """Without the entry, `listen` no longer fetches the person's Open Wearables user."""
    users = tmp_path / "users.json"
    entries = [{"user_id": "u-1", "person_id": "p001"}, {"user_id": "u-2", "person_id": "p002"}]
    users.write_text(json.dumps({"schema": openwearables.USERS_SCHEMA, "users": entries}))
    os.chmod(users, 0o600)
    done = erase.erase("p001", [users], *_rules(), dry_run=False)
    assert done.complete and [i.kind for i in done.items] == [erase.USERS]
    assert json.loads(users.read_text())["users"] == entries[1:]
    assert stat.S_IMODE(users.stat().st_mode) == 0o600


def _rules():
    from bodybaseline import rules, safety

    return rules.load(), safety.load()


def test_recorded_answers_from_the_persons_data_are_matched(tmp_path):
    result = demo.run(tmp_path / "demo")
    result.data.chmod(0o600)
    code, out, _ = run(["erase", "p001", result.directory, "--receipt", tmp_path / "r.json"])
    assert code == 0 and "2 rows removed" in out  # the writer's answer and the judge's
    assert result.recording.read_text() == ""
    assert stat.S_IMODE(os.stat(result.data).st_mode) == 0o600  # permissions are kept
    assert not list(result.directory.glob(".*writing*"))


def test_rows_left_in_a_recording_keep_the_erasure_incomplete(tmp_path):
    result = demo.run(tmp_path / "demo")
    someone_else = {"key": "0" * 64, "model": "m", "text": "{}", "input_tokens": 0}
    with result.recording.open("a") as handle:
        handle.write(json.dumps(someone_else | {"output_tokens": 0, "seconds": 0}) + "\n")
    code, out, _ = run(["erase", "p001", result.directory, "--receipt", tmp_path / "r.json"])
    assert code == 1
    assert "complete: no (1 recording keeps rows that cannot be shown to be someone else's" in out
    receipt = json.loads((tmp_path / "r.json").read_text())
    (recording,) = [f for f in receipt["files"] if f["kind"] == erase.RECORDING]
    assert recording["found"] == 2 and recording["rows_left_unattributed"] == 1
    assert receipt["complete"] is False


def test_a_recording_without_the_persons_data_cannot_be_checked(tmp_path):
    result = demo.run(tmp_path / "demo")
    code, out, _ = run(["erase", "p001", result.recording, "--receipt", tmp_path / "r.json"])
    assert code == 1
    assert "none of the person's daily data was among the files" in out
    assert f"cannot tell whether p001 is in {result.recording}" in out
    assert len(result.recording.read_text().splitlines()) == 2  # nothing guessed, nothing removed


def test_a_file_it_does_not_know_is_listed_and_the_erasure_is_incomplete(store, tmp_path):
    (store / "notes.md").write_text("p001 called on Monday\n")
    (store / "copy.csv").write_text("a,b\n1,2\n")
    code, out, _ = run(["erase", "p001", store, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "complete: no (2 files not checked)" in out
    assert "not a kind of file bodybaseline writes" in out and "a CSV without the daily" in out
    receipt = json.loads((tmp_path / "r.json").read_text())
    unchecked = {f["path"]: f["not_checked"] for f in receipt["files"] if f["kind"] is None}
    assert set(unchecked) == {str(store / "notes.md"), str(store / "copy.csv")}
    assert (store / "notes.md").read_text() == "p001 called on Monday\n"  # left as it was


def test_a_dry_run_changes_nothing(store):
    before = {p: sha(p) for p in erase.files([store])}
    code, out, _ = run(["erase", "p001", store, "--dry-run"])
    assert code == 0 and "nothing was changed" in out and "file to delete" in out
    assert {p: sha(p) for p in erase.files([store])} == before


def test_a_receipt_is_needed(store):
    code, _, err = run(["erase", "p001", store])
    assert code == 2 and "--receipt is needed" in err


def test_a_missing_path_stops_before_anything_changes(store, tmp_path):
    before = {p: sha(p) for p in erase.files([store])}
    code, _, err = run(["erase", "p001", store, tmp_path / "nowhere", "--receipt", "r.json"])
    assert code == 2 and "no such file or folder" in err
    assert {p: sha(p) for p in erase.files([store])} == before


def test_a_failed_write_leaves_the_old_file(store, monkeypatch):
    data = store / "daily.csv"
    before = sha(data)

    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(erase.os, "replace", broken)
    with pytest.raises(OSError):
        erase.remove(data, erase.DAILY, "p001", erase.Match())
    assert sha(data) == before and not list(store.glob(".*writing*"))


def test_an_earlier_receipt_is_kept(store, tmp_path):
    first = store / "receipt-1.json"
    assert run(["erase", "p001", store, "--receipt", first])[0] == 0
    kept = sha(first)
    code, out, _ = run(["erase", "p002", store, "--receipt", tmp_path / "receipt-2.json"])
    assert code == 0 and "kept: a receipt" in out
    assert sha(first) == kept


def test_the_daily_columns_are_what_makes_a_csv_daily_data(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text(",".join(FIELDS) + "\n")
    assert erase.classify(path)[0] == erase.DAILY


def test_a_file_that_cannot_be_changed_does_not_stop_the_others(store, tmp_path):
    locked = store / "locked"
    locked.mkdir()
    (store / "advice-p001.json").rename(locked / "advice-p001.json")
    locked.chmod(0o500)  # the file can be read, but not deleted
    try:
        code, out, _ = run(["erase", "p001", store, "--receipt", tmp_path / "r.json"])
    finally:
        locked.chmod(0o700)
    assert code == 1
    assert "could not be changed (PermissionError)" in out and "1 file could not be changed" in out
    assert lines_of(store / "daily.csv", "p001") == []  # the rest went ahead
    receipt = json.loads((tmp_path / "r.json").read_text())
    (failed,) = [f for f in receipt["files"] if "error" in f]
    assert failed["path"].endswith("advice-p001.json") and failed["person_left"] == 1


def test_a_corrupt_file_is_listed_and_the_rest_goes_ahead(store, tmp_path):
    broken = {"schema": "bodybaseline.daily/1", "observations": "not a list"}
    (store / "broken.json").write_text(json.dumps(broken))
    code, out, _ = run(["erase", "p001", store, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "cannot be read as daily data" in out
    assert lines_of(store / "daily.csv", "p001") == []


def test_no_prompt_from_the_person_still_leaves_other_rows_unproven(tmp_path):
    """p001 never had a recent finding, so none of the recording is theirs as far as these
    rules go; the rows left still cannot be proven to be someone else's."""
    folder = tmp_path / "store"
    write_cohort([generate_person("p001", seed=7, days=30, scenarios=[])], folder, seed=7)
    row = {"key": "0" * 64, "model": "m", "text": "{}"}
    (folder / "rec.jsonl").write_text(json.dumps(row) + "\n")
    code, out, _ = run(["erase", "p001", folder, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "1 recording keeps rows that cannot be shown" in out
    assert "cannot tell whether" not in out


class Answer:
    model = "scripted"

    def complete(self, system, prompt, schema):
        return llm.Completion("{}", input_tokens=0, output_tokens=0, seconds=0.0)


def recorded(folder: Path, people: list[str]) -> Path:
    """A recording made by `advise` for each person: its rows carry random marks, and the map
    from marks to people sits next to it. (With this seed p002's findings call for a doctor, so
    no model is asked for them; p003 is asked.)"""
    rules, safety_rules = _rules()
    path = folder / "rec.jsonl"
    backend = llm.RecordingBackend(Answer(), path)
    for person in people:
        generated = generate_person(person, seed=7, scenarios=["illness_onset"])
        analysis = analyse_person(person, daily.group(generated.observations)[person], rules)
        events = consent.synthetic([person], date(2026, 1, 5))
        end = generated.scenarios[0].end
        advice.advise(analysis, rules, safety_rules, backend, end, consent=events)
    return path


def test_marked_rows_go_by_their_mark_without_the_daily_data(tmp_path):
    path = recorded(tmp_path, ["p001", "p003"])
    subjects = llm.subjects_path(path)
    marks = llm.Subjects(subjects).read()
    receipt = tmp_path / "r.json"
    code, out, _ = run(["erase", "p001", path, subjects, "--receipt", receipt])
    assert code == 0 and "complete: yes" in out
    assert "rows matched by the person's random mark from 1 subjects map" in out

    assert {json.loads(line)["subject"] for line in path.read_text().splitlines()} == {
        marks["p003"]
    }
    assert llm.Subjects(subjects).read() == {"p003": marks["p003"]}  # the way back is gone
    assert stat.S_IMODE(subjects.stat().st_mode) == 0o600
    (recording,) = [
        f for f in json.loads(receipt.read_text())["files"] if f["kind"] == "model recording"
    ]
    assert recording["rows_left_marked_as_someone_elses"] >= 1
    assert "rows_left_unattributed" not in recording
    assert marks["p001"] not in receipt.read_text() and marks["p001"] not in out


def test_without_the_map_marked_rows_cannot_be_told_apart(tmp_path):
    path = recorded(tmp_path, ["p001", "p003"])
    before = path.read_text()
    code, out, _ = run(["erase", "p001", path, "--receipt", tmp_path / "r.json"])
    assert code == 1 and "no subjects map among the files" in out
    assert f"cannot tell whether p001 is in {path}" in out
    assert "1 recording keeps rows that cannot be shown to be someone else's" in out
    assert path.read_text() == before  # nothing guessed, nothing removed


def test_subjects_needs_record(tmp_path):
    data, _ = write_cohort([generate_person("p001", seed=7, days=20, scenarios=[])], tmp_path, 7)
    code, _, err = run(["advise", data, "--subjects", tmp_path / "s.json"])
    assert code == 2 and "--subjects needs --record" in err
