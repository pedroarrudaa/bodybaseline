import json
import tempfile

import pytest

from bodybaseline import advice, advice_eval, claims_eval, daily, demo, safety, synth
from bodybaseline import rules as rules_module
from bodybaseline.cli import main
from bodybaseline.findings import analyse, analyse_person
from bodybaseline.llm import RecordingBackend
from bodybaseline.synth import Truth, generate_cohort, write_cohort

from .test_advice_eval import Citing

RULES = rules_module.load()
SAFETY = safety.load()


@pytest.fixture(scope="module")
def results():
    generated = generate_cohort(10, seed=7, days=150)
    analyses = analyse([o for p in generated for o in p.observations], RULES)
    return claims_eval.run(analyses, SAFETY, findings=10, seed=1)


def test_every_category_is_made(results):
    made = results.by_category()
    own = [c for c, (kind, _) in claims_eval.CATEGORIES.items() if kind != claims_eval.RECORDED]
    own = [c for c in own if not c.startswith("model ")]
    assert set(own) <= set(made)
    assert results.findings == 10 and results.answers == 0


def test_the_citation_check_lets_generated_mistakes_through_and_the_whole_check_does_not(
    results,
):
    generated = results.accepted((claims_eval.GENERATED,), "citation_check")
    assert generated and all(generated)
    assert not any(results.accepted((claims_eval.GENERATED,), "whole_check"))
    assert not any(results.blocked(claims_eval.TRUE, "whole_check"))


def test_written_mistakes_show_what_no_code_check_reads(results):
    written = results.accepted((claims_eval.WRITTEN,), "whole_check")
    assert len(written) == 4 * 10 and sum(written) > len(written) / 2


def test_mistakes_are_made_from_model_sentences():
    shown = demo.run(tempfile.mkdtemp()).advice
    person = synth.generate_person(demo.PERSON, demo.SEED, scenarios=list(demo.SCENARIOS))
    metrics = daily.group(person.observations)[demo.PERSON]
    cases = claims_eval.recorded([shown], [analyse_person(demo.PERSON, metrics, RULES)])
    categories = {c.category for c in cases}
    assert {"recorded", "model direction", "model swapped", "model unit"} <= categories
    outcomes = [claims_eval.judge(c, SAFETY) for c in cases]
    assert all(o.whole_check for o in outcomes if o.case.category == "recorded")
    assert not any(o.whole_check for o in outcomes if o.case.mistake)


def test_flip_swap_and_reunit():
    (part, _) = claims_eval.parts(
        next(f for f in _demo_findings() if f.id.startswith("recovery_strain"))
    )
    first = claims_eval._restated(part)[0]
    assert "below your usual range" in claims_eval.flip(first)
    assert "(6 bpm lower)" in claims_eval.flip(first)
    assert "at 66 bpm on average against a usual 72 bpm" in claims_eval.swap(first, part)
    assert "at 72 ms on average against a usual 66 ms" in claims_eval.reunit(first, part)


def _demo_findings():
    return demo.run(tempfile.mkdtemp()).advice.findings


def test_claims_eval_command(tmp_path, capsys):
    generated = generate_cohort(6, seed=7, days=150)
    data, _ = write_cohort(generated, tmp_path / "cohort", seed=7)
    observations = [o for p in generated for o in p.observations]
    analyses = analyse(observations, RULES)
    truth = {p.person_id: Truth(p.start, p.days, tuple(p.scenarios)) for p in generated}
    found = advice_eval.paths(analyses, truth, RULES, SAFETY)
    chosen = advice_eval.sample(found, analyses, truth, 2, seed=1, lookback_days=14)
    recording = tmp_path / "rec.jsonl"
    advice_eval.answers(chosen, analyses, RULES, SAFETY, RecordingBackend(Citing(), recording))

    out, document = tmp_path / "c.md", tmp_path / "c.json"
    args = ["claims-eval", str(data.parent), "--findings", "10", "--out", str(out)]
    assert main([*args, "--json", str(document)]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("# Claims eval") and out.read_text() + "\n" == printed
    results = json.loads(document.read_text())["results"]
    assert 0 < results["findings"] <= 10 and results["model_sentences"] == 0
    assert results["mistakes_accepted"]["whole_check"]["count"] > 0  # the written ones

    args = ["claims-eval", str(data.parent), "--findings", "10", "--replay", str(recording)]
    assert main([*args, "--sample", "2", "--json", str(document)]) == 0
    printed = capsys.readouterr().out
    assert "model sentences blocked" in printed and "--sample 2 --seed 1" in printed
    results = json.loads(document.read_text())["results"]
    assert results["model_sentences"] > 0
    assert results["model_sentences_blocked"]["whole_check"]["count"] == 0
    assert results["other_errors"] == []
    assert (
        sum(results["written_mistakes_accepted"].values())
        == (results["mistakes_accepted"]["whole_check"]["count"])
    )

    assert main(["claims-eval", str(data.parent), "--findings", "0"]) == 2
    assert "--findings must be 1 or more" in capsys.readouterr().err


def test_advice_still_shows_the_recorded_demo_answer():
    shown = demo.run(tempfile.mkdtemp()).advice
    assert shown.kind == advice.ADVICE and shown.dropped == ()
