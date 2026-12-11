"""`bodybaseline retention-eval`: the advice from all the data, against the advice from only the
last days of it."""

import contextlib
import io
import json

import pytest

from bodybaseline import retention_eval, rules, safety
from bodybaseline.cli import main
from bodybaseline.synth import generate_cohort, write_cohort

RULES = rules.load()
SAFETY = safety.load()
DAYS = 90


@pytest.fixture(scope="module")
def cohort():
    return [o for person in generate_cohort(4, seed=7, days=DAYS) for o in person.observations]


@pytest.fixture(scope="module")
def results(cohort):
    return {k.keep_days: k for k in retention_eval.compare(cohort, RULES, SAFETY, [30, 60, 89])}


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


def test_only_days_with_a_longer_history_are_compared(results):
    for keep, kept in results.items():
        assert kept.people == 4 and kept.compared == 4 * (DAYS - keep)
        assert kept.same + kept.different == kept.compared


def test_dropping_only_the_first_day_changes_nothing(results):
    """A day's baseline looks back 28 days, so the first day of 90 no longer counts at the end."""
    kept = results[89]
    assert kept.compared == 4 and kept.same == 4


def test_a_short_history_changes_what_people_are_shown(results):
    kept = results[30]
    assert kept.different > 0 and kept.people_changed
    assert kept.different == sum(kept.changes.values()) + kept.other_prompt


def test_the_same_data_gives_the_same_advice(cohort):
    rows = [o for o in cohort if o.person_id == "p001"]
    last = max(o.day for o in rows)
    first = retention_eval.shown(rows, "p001", RULES, SAFETY, last)
    assert retention_eval.shown(list(reversed(rows)), "p001", RULES, SAFETY, last) == first


def test_the_report_names_the_shortest_limit_with_no_difference(results):
    text = retention_eval.markdown(list(results.values()), {"date": "2026-12-11"})
    assert "| 30 | 240 |" in text
    assert ("## Path changes" in text) == any(k.changes for k in results.values())
    clean = [k for k, v in results.items() if not v.different]
    assert f"with no difference:** {min(clean)} days" in text


def test_the_command_writes_both_reports(tmp_path):
    write_cohort(generate_cohort(2, seed=7, days=70), tmp_path / "c", seed=7)
    out, document = tmp_path / "r.md", tmp_path / "r.json"
    argv = ["retention-eval", tmp_path / "c", "--keep-days", "60,30", "--out", out]
    code, printed, _ = run([*argv, "--json", document])
    assert code == 0 and printed.startswith("# Retention eval")
    assert out.read_text() + "\n" == printed
    results = json.loads(document.read_text())["results"]
    assert [r["keep_days"] for r in results] == [30, 60]
    assert results[1]["person_days_compared"] == 2 * 10


@pytest.mark.parametrize("given", ["0", "thirty", ""])
def test_keep_days_must_be_whole_numbers_of_one_or_more(tmp_path, given):
    code, _, err = run(["retention-eval", tmp_path, "--keep-days", given])
    assert code == 2 and "--keep-days" in err
