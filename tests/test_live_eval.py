"""`bodybaseline live-eval`: synthetic data arriving day by day, merged with `update`."""

import contextlib
import io
import json
import random
from datetime import date, timedelta

import pytest

from bodybaseline import live_eval, rules, safety, update
from bodybaseline.cli import main
from bodybaseline.synth import generate_cohort, generate_person, write_cohort

RULES = rules.load()
SAFETY = safety.load()
LATE = live_eval.Arrivals(late=0.3, max_delay=3, revised=0.2)


@pytest.fixture(scope="module")
def cohort():
    return [o for person in generate_cohort(3, seed=7, days=60) for o in person.observations]


@pytest.fixture(scope="module")
def person(cohort):
    """Arrivals are drawn one person at a time."""
    return [o for o in cohort if o.person_id == "p001"]


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


def test_on_time_values_arrive_on_their_day_and_final(person):
    found = live_eval.arrivals(person, live_eval.Arrivals(), random.Random(1))
    assert all(a.first == a.final == a.obs.day and a.provisional is None for a in found)


def test_late_and_revised_values_stay_within_their_limits(person):
    found = live_eval.arrivals(person, LATE, random.Random(1))
    again = live_eval.arrivals(person, LATE, random.Random(1))
    assert found == again  # the same seed gives the same arrivals
    delays = [(a.first - a.obs.day).days for a in found]
    assert 0 < sum(1 for d in delays if d) < len(found) and max(delays) <= LATE.max_delay
    revised = [a for a in found if a.provisional is not None]
    assert revised
    for a in revised:
        assert 1 <= (a.final - a.first).days <= LATE.revise_delay
        assert abs(a.provisional / a.obs.value - 1) <= LATE.spread + 1e-9


def test_the_source_holds_the_provisional_value_until_the_final_one_comes(person):
    found = live_eval.arrivals(person, LATE, random.Random(1))
    a = next(a for a in found if a.provisional is not None)
    start = a.obs.day - timedelta(10)
    assert a.obs not in live_eval.held(found, a.first - timedelta(1), start)
    (early,) = [
        o
        for o in live_eval.held(found, a.first, start)
        if o.day == a.obs.day and o.metric is a.obs.metric
    ]
    assert early.value == a.provisional
    assert a.obs in live_eval.held(found, a.final, start)


def test_a_new_name_over_the_same_days_is_a_moved_finding_not_a_new_one():
    day = date(2026, 3, 1)

    def period(kind, start, end):
        return (kind, day + timedelta(start), day + timedelta(end))

    gone = [period("steps_low", 0, 5), period("sleep_short", 0, 3)]
    new = [period("steps_low", 1, 6), period("steps_low", 20, 22)]
    assert live_eval.sort_out(gone, new) == (1, 1, 1)  # appeared, moved, taken back
    # Two removed and one added over both: each is paired once, so one is taken back.
    merged = live_eval.sort_out([period("a", 0, 0), period("a", 0, 1)], [period("a", 0, 1)])
    assert merged == (0, 1, 1)
    assert live_eval.sort_out([], []) == (0, 0, 0)


def assert_counts_add_up(observations, result):
    """What appeared, less what was taken back, is what computing everything at once finds."""
    people = sorted({o.person_id for o in observations})
    at_once = [
        update.state([o for o in observations if o.person_id == p], p, RULES, SAFETY)
        for p in people
    ]
    assert result.findings[0] - result.findings[2] == sum(len(s.analysis.findings) for s in at_once)
    assert result.flags[0] - result.flags[2] == sum(len(s.flags) for s in at_once)


def test_every_way_ends_where_computing_everything_at_once_ends(cohort):
    on_time, late = live_eval.measure(cohort, RULES, SAFETY, LATE, fetch_days=7)
    for result in (on_time, late):
        assert result.people == 3 and result.equal_end == 3
        assert result.calls_needed <= result.calls_every
        assert result.changed <= result.updates == len(result.seconds)
        assert_counts_add_up(cohort, result)
    assert on_time.updates == 3 * 60  # one a day, and nothing comes after the last day
    assert late.updates > on_time.updates


def test_late_values_move_and_take_back_what_was_shown():
    people = [
        generate_person(
            "p001", 7, 90, scenarios=["very_high_resting_heart_rate", "training_overload"]
        ),
        generate_person("p002", 7, 90, scenarios=["illness_onset", "sleep_debt"]),
    ]
    observations = [o for p in people for o in p.observations]
    on_time, late = live_eval.measure(observations, RULES, SAFETY, LATE, seed=2)
    # On time, a value never changes an earlier day, so nothing shown moves or is taken back.
    assert on_time.findings[1:] == on_time.flags[1:] == (0, 0)
    # Late and revised: with this seed a finding moves, and a red flag moves and one is taken back.
    assert late.findings[1] and late.flags[1] and late.flags[2]
    for result in (on_time, late):
        assert result.equal_end == 2
        assert_counts_add_up(observations, result)


def test_a_fetch_shorter_than_the_delays_loses_values(cohort):
    always_late = live_eval.Arrivals(late=1.0, max_delay=3)
    _, late = live_eval.measure(cohort, RULES, SAFETY, always_late, fetch_days=1)
    assert late.equal_end == 0


def test_the_command_writes_both_reports(tmp_path):
    write_cohort(generate_cohort(2, seed=7, days=40), tmp_path / "c", seed=7)
    out, document = tmp_path / "r.md", tmp_path / "r.json"
    code, printed, _ = run(["live-eval", tmp_path / "c", "--out", out, "--json", document])
    assert code == 0 and printed.startswith("# Live updates eval")
    assert out.read_text() + "\n" == printed
    runs = json.loads(document.read_text())["runs"]
    assert [r["name"] for r in runs] == ["on time", "late and revised"]
    assert all(r["end_state_equal_to_computing_at_once"] == 2 for r in runs)
    assert set(runs[1]["findings"]) == set(runs[1]["red_flags"]) == set(live_eval.SORTED)


@pytest.mark.parametrize(
    "given", [["--fetch-days", "0"], ["--late", "1.5"], ["--revised", "-0.1"], ["--max-delay", "0"]]
)
def test_settings_out_of_range_are_refused(tmp_path, given):
    code, _, err = run(["live-eval", tmp_path, *given])
    assert code == 2 and "--" in err
