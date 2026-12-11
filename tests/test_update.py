"""`bodybaseline update`: the period ends up holding exactly the new rows, the rest of the file
stays as it was, and what changed is said with ids, days and counts, never a value."""

import contextlib
import dataclasses
import hashlib
import io
import json
import os
import random
import stat
from datetime import date, timedelta
from pathlib import Path

import pytest

from bodybaseline import daily, rules, safety, update
from bodybaseline.cli import main
from bodybaseline.daily import DataError, Metric
from bodybaseline.synth import generate_person

RULES = rules.load()
SAFETY = safety.load()
CANARY = "987.654"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


def key(o):
    return (o.person_id, o.day, o.metric.value)


@pytest.fixture(scope="module")
def source():
    """What the source holds: two synthetic people over 120 days."""
    people = [generate_person(p, seed=7, days=120, scenarios=[]) for p in ("p001", "p002")]
    return [o for p in people for o in p.observations]


def last_day(observations) -> date:
    return max(o.day for o in observations)


def rows(observations, person, start, end):
    return [o for o in observations if o.person_id == person and start <= o.day <= end]


def written(path: Path, observations) -> Path:
    daily.write(observations, path)
    return path


def test_late_and_revised_rows_end_as_the_source_has_them(source, tmp_path):
    end = last_day(source)
    cut, start = end - timedelta(3), end - timedelta(6)
    late = [o for o in source if o.day <= cut]  # the last three days have not synced yet
    short = next(o for o in late if o.person_id == "p001" and o.day == cut)
    late = [dataclasses.replace(o, value=o.value + 1) if o == short else o for o in late]
    data = written(tmp_path / "daily.csv", late)  # and one value has been revised since
    data.chmod(0o600)
    others = [line for line in data.read_text().splitlines() if line.startswith("p002,")]

    new = written(tmp_path / "new.csv", rows(source, "p001", start, end))
    argv = ["update", data, "--new", new, "--from", start, "--to", end]
    code, out, err = run(argv)
    assert code == 0, out + err
    assert "1 changed" in out and "wrote" in out

    want = [o for o in source if o.person_id == "p001" and o.day <= end]
    want += [o for o in source if o.person_id == "p002" and o.day <= cut]
    assert sorted(daily.read(data), key=key) == sorted(want, key=key)
    assert [line for line in data.read_text().splitlines() if line.startswith("p002,")] == others
    assert stat.S_IMODE(os.stat(data).st_mode) == 0o600
    assert not list(tmp_path.glob(".*writing*"))


def test_a_value_gone_at_the_source_is_removed(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", source)
    period = rows(source, "p001", end - timedelta(6), end)
    gone = period[3]
    new = [o for o in period if o != gone]
    done = update.apply(data, new, end - timedelta(6), end, RULES, SAFETY)
    assert (done.removed, done.added, done.changed) == (1, 0, 0)
    assert key(gone) not in {key(o) for o in daily.read(data)}


def test_the_same_rows_again_change_nothing_and_write_nothing(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", source)
    before, mtime = sha(data), data.stat().st_mtime_ns
    new = written(tmp_path / "new.csv", rows(source, "p001", end - timedelta(6), end))
    code, out, _ = run(["update", data, "--new", new, "--from", end - timedelta(6), "--to", end])
    assert code == 0 and "nothing changed" in out and "the last advice still stands" in out
    assert "days with another result: none" in out
    assert sha(data) == before and data.stat().st_mtime_ns == mtime


def test_a_change_never_moves_an_earlier_day(source):
    """A day is scored from the days before it, so a new value can only move its own day and
    the days after it."""
    pick = random.Random(1)
    mine = [o for o in source if o.person_id == "p001"]
    for _ in range(6):
        target = pick.choice(mine)
        new = [dataclasses.replace(target, value=target.value * 1.4)]
        _, done = update.compare(source, new, "p001", target.day, target.day, RULES, SAFETY)
        assert done.changed == 1 and target.metric in done.days
        assert all(day >= target.day for days in done.days.values() for day in days)


def test_an_old_revision_leaves_the_advice_standing(source):
    """A value from months ago moves baselines for a few weeks after it, but nothing in the last
    14 days, so no model needs to be asked again."""
    mine = [o for o in source if o.person_id == "p001"]
    first = min(o.day for o in mine)
    old = next(o for o in mine if o.day >= first + timedelta(30))
    new = [dataclasses.replace(old, value=old.value * 0.5)]
    _, done = update.compare(source, new, "p001", old.day, old.day, RULES, SAFETY)
    assert done.days and done.advice == update.UNCHANGED and not done.model_needed


def test_a_red_flag_brings_the_escalation_message(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", source)
    start = end - timedelta(3)
    new = [
        dataclasses.replace(o, value=120.0) if o.metric is Metric.RESTING_HEART_RATE else o
        for o in rows(source, "p001", start, end)
    ]
    new_file = written(tmp_path / "new.csv", new)
    code, out, _ = run(["update", data, "--new", new_file, "--from", start, "--to", end])
    assert code == 0 and "resting_heart_rate_very_high@" in out
    assert "advice: now the escalation message" in out


def test_a_new_person_starts_with_no_advice_before(source):
    end = last_day(source)
    new = [
        dataclasses.replace(o, person_id="p003")
        for o in rows(source, "p001", end - timedelta(59), end)
    ]
    _, done = update.compare(source, new, "p003", end - timedelta(59), end, RULES, SAFETY)
    assert done.before is None and done.after is not None and done.added == len(new)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("outside", "new rows are outside"),
        ("another", "new rows are for another person than p001"),
        ("reversed", "--from is after --to"),
    ],
)
def test_rows_that_do_not_fit_stop_before_anything_changes(source, tmp_path, change, message):
    end = last_day(source)
    start = end - timedelta(6)
    data = written(tmp_path / "daily.csv", source)
    before = sha(data)
    new = rows(source, "p001", start, end)
    if change == "outside":
        new = rows(source, "p001", start - timedelta(2), end)
    elif change == "another":
        new = new + rows(source, "p002", start, end)
    first, last = (end, start) if change == "reversed" else (start, end)
    with pytest.raises(DataError, match=message):
        update.apply(data, new, first, last, RULES, SAFETY, person_id="p001")
    assert sha(data) == before


def test_several_people_need_a_person(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", source)
    new = written(tmp_path / "new.csv", [o for o in source if o.day == end])
    code, _, err = run(["update", data, "--new", new, "--from", end, "--to", end])
    assert code == 2 and "give --person" in err


def test_a_missing_file_is_named(tmp_path):
    new = written(tmp_path / "new.csv", generate_person("p001", seed=7, days=3).observations)
    code, _, err = run(
        [
            "update",
            tmp_path / "none.csv",
            "--new",
            new,
            "--from",
            "2026-01-05",
            "--to",
            "2026-01-07",
        ]
    )
    assert code == 2 and "make the first one with fetch" in err


def test_json_daily_data_too(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.json", [o for o in source if o.day < end])
    new = rows(source, "p001", end, end)
    done = update.apply(data, new, end, end, RULES, SAFETY)
    assert done.added == len(new)
    want = [o for o in source if o.day < end or o.person_id == "p001"]
    assert sorted(daily.read(data), key=key) == sorted(want, key=key)


def test_a_dry_run_writes_nothing(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", [o for o in source if o.day < end])
    before = sha(data)
    new = written(tmp_path / "new.csv", rows(source, "p001", end, end))
    code, out, _ = run(["update", data, "--new", new, "--from", end, "--to", end, "--dry-run"])
    assert code == 0 and "rows added" in out and "was not changed" in out
    assert sha(data) == before


def test_a_file_that_does_not_read_back_as_meant_is_not_used(source, tmp_path, monkeypatch):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", [o for o in source if o.day < end])
    before = sha(data)
    read = daily.read

    def lossy(path):
        found = read(path)
        return found[:-1] if ".writing" in str(path) else found

    monkeypatch.setattr(update.daily, "read", lossy)
    with pytest.raises(DataError, match="does not read back as meant"):
        update.apply(data, rows(source, "p001", end, end), end, end, RULES, SAFETY)
    assert sha(data) == before and not list(tmp_path.glob(".*writing*"))


def test_no_value_is_printed_or_written_to_the_changes(source, tmp_path):
    end = last_day(source)
    data = written(tmp_path / "daily.csv", source)
    period = rows(source, "p001", end - timedelta(2), end)
    new = [
        dataclasses.replace(o, value=float(CANARY)) if o.metric is Metric.STEPS else o
        for o in period
    ]
    new_file = written(tmp_path / "new.csv", new)
    changes = tmp_path / "changes.json"
    argv = ["update", data, "--new", new_file, "--from", end - timedelta(2), "--to", end]
    code, out, err = run([*argv, "--json", changes])
    assert code == 0 and CANARY in new_file.read_text()
    assert CANARY not in out + err and CANARY not in changes.read_text()
    document = json.loads(changes.read_text())
    assert document["rows"]["changed"] >= 1 and isinstance(document["model_needed"], bool)
