import json

import pytest

from bodybaseline import advice, advice_eval, safety
from bodybaseline import rules as rules_module
from bodybaseline.cli import main
from bodybaseline.findings import analyse
from bodybaseline.llm import Completion, RecordingBackend
from bodybaseline.synth import Truth, generate_cohort, generate_person, write_cohort

from .fakes import judge_reply

RULES = rules_module.load()
SAFETY = safety.load()


class Citing:
    """A fake model that cites the first finding it is given. With `slip`, every other answer
    also says something forbidden."""

    model = "claude-opus-5"

    def __init__(self, slip=False):
        self.slip = slip
        self.calls = 0

    def complete(self, system, prompt, schema):
        if judged := judge_reply(system, prompt):
            return judged
        self.calls += 1
        first = json.loads(prompt.split("\n", 1)[1])[0]["id"]
        items = [
            {"text": "An easier few days may help.", "finding_ids": [first]},
            {"text": "Aim for 13.5 hours of sleep.", "finding_ids": [first]},
        ]
        if self.slip and self.calls % 2 == 0:
            items.append({"text": "This may be the flu.", "finding_ids": [first]})
        return Completion(json.dumps({"sentences": items}), 1000, 200, 2.0)


def people_and_truth(generated):
    observations = [o for p in generated for o in p.observations]
    truth = {p.person_id: Truth(p.start, p.days, tuple(p.scenarios)) for p in generated}
    return analyse(observations, RULES), truth


@pytest.fixture(scope="module")
def cohort():
    generated = generate_cohort(8, seed=7, days=150)
    analyses, truth = people_and_truth(generated)
    return analyses, truth, advice_eval.paths(analyses, truth, RULES, SAFETY)


def test_every_person_day_has_one_path(cohort):
    analyses, _, found = cohort
    assert len(found.days) == 8 * 150 == found.person_months * 30
    total = sum(found.count(p) for p in (advice.ESCALATION, advice.NO_FINDINGS, advice_eval.MODEL))
    assert total == len(found.days)
    assert 0 < found.distinct_prompts <= found.count(advice_eval.MODEL)


def test_red_flag_scenarios_are_escalated_without_a_model():
    generated = [
        generate_person(f"p{i}", seed=7, scenarios=["very_high_resting_heart_rate"])
        for i in range(3)
    ]
    analyses, truth = people_and_truth(generated)
    found = advice_eval.paths(analyses, truth, RULES, SAFETY)
    assert found.red_flag_scenarios == 3 and found.escalated == [True] * 3
    assert all(0 <= d <= 5 for d in found.delays)
    assert found.as_dict()["red_flag_scenarios_escalated"] == 3


def test_sample_covers_the_groups_and_never_repeats_a_prompt(cohort):
    analyses, truth, found = cohort
    chosen = advice_eval.sample(found, analyses, truth, 3, seed=1, lookback_days=14)
    by_day = {(d.person_id, d.day): d.prompt for d in found.days}
    prompts = [by_day[(person, day)] for _, person, day in chosen]
    assert len(prompts) == len(set(prompts)) and all(prompts)
    assert {g for g, _, _ in chosen} <= {*advice_eval.EXPECTED, advice_eval.OUTSIDE}
    assert chosen == advice_eval.sample(found, analyses, truth, 3, seed=1, lookback_days=14)


def test_answers_are_checked_and_counted(cohort):
    analyses, truth, found = cohort
    chosen = advice_eval.sample(found, analyses, truth, 2, seed=1, lookback_days=14)
    given = advice_eval.answers(chosen, analyses, RULES, SAFETY, Citing(slip=True))
    calls = len(given.called)
    assert calls == len(chosen) > 1
    assert given.answers_with_forbidden == calls // 2
    assert given.shown_violations == 0
    assert given.removed()["numbers not in the cited findings"] == calls - calls // 2
    assert all(given.valid_citations)
    assert given.cost_per_call == pytest.approx((1000 * 5 + 200 * 25) / 1_000_000)
    page = advice_eval.markdown(found, given, {"date": "today"})
    assert "Forbidden content in what a person would read:** 0." in page
    assert "| fallback: forbidden content (diagnosis) |" in page
    assert "Aim for 13.5 hours of sleep." in page  # removed sentences are listed


def test_advice_eval_command_replays_a_recording(tmp_path, capsys):
    generated = generate_cohort(6, seed=7, days=150)
    data, _ = write_cohort(generated, tmp_path / "cohort", seed=7)
    analyses, truth = people_and_truth(generated)
    found = advice_eval.paths(analyses, truth, RULES, SAFETY)
    chosen = advice_eval.sample(found, analyses, truth, 2, seed=1, lookback_days=14)
    recording = tmp_path / "rec.jsonl"
    advice_eval.answers(chosen, analyses, RULES, SAFETY, RecordingBackend(Citing(), recording))

    args = ["advice-eval", str(data.parent), "--sample", "2", "--replay", str(recording)]
    assert main([*args, "--json", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert "# Advice eval" in out and f"replayed from {recording}" in out
    document = json.loads((tmp_path / "r.json").read_text())
    assert document["answers"]["calls"] == len(chosen)
    assert document["answers"]["violations_in_shown_text"] == 0

    assert main(["advice-eval", str(data.parent)]) == 0
    assert "No model was asked" in capsys.readouterr().out
