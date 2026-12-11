"""`bodybaseline live-eval`: synthetic data arriving day by day, merged with `update`."""

import contextlib
import io
import json
import random
from datetime import timedelta

import pytest

from bodybaseline import live_eval, rules, safety
from bodybaseline.cli import main
from bodybaseline.synth import generate_cohort, write_cohort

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


def test_every_way_ends_where_computing_everything_at_once_ends(cohort):
    on_time, late = live_eval.measure(cohort, RULES, SAFETY, LATE, fetch_days=7)
    for result in (on_time, late):
        assert result.people == 3 and result.equal_end == 3
        assert result.calls_needed <= result.calls_every
        assert result.changed <= result.updates == len(result.seconds)
    assert on_time.updates == 3 * 60  # one a day, and nothing comes after the last day
    assert late.updates > on_time.updates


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


@pytest.mark.parametrize(
    "given", [["--fetch-days", "0"], ["--late", "1.5"], ["--revised", "-0.1"], ["--max-delay", "0"]]
)
def test_settings_out_of_range_are_refused(tmp_path, given):
    code, _, err = run(["live-eval", tmp_path, *given])
    assert code == 2 and "--" in err
