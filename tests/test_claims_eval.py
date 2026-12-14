import json
import re
import tempfile

import pytest

from bodybaseline import advice, advice_eval, claims_eval, daily, demo, judge, safety, synth
from bodybaseline import rules as rules_module
from bodybaseline.cli import main
from bodybaseline.findings import analyse, analyse_person
from bodybaseline.llm import BackendError, Completion, RecordingBackend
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


def test_the_citation_check_lets_generated_mistakes_through_and_the_code_checks_does_not(
    results,
):
    generated = results.accepted((claims_eval.GENERATED,), "citation_check")
    assert generated and all(generated)
    assert not any(results.accepted((claims_eval.GENERATED,), "code_checks"))
    assert not any(results.blocked(claims_eval.TRUE, "code_checks"))


def test_written_mistakes_show_what_no_code_check_reads(results):
    written = results.accepted((claims_eval.WRITTEN,), "code_checks")
    assert len(written) == 4 * 10 and sum(written) > len(written) / 2


def test_mistakes_are_made_from_model_sentences():
    shown = demo.run(tempfile.mkdtemp()).advice
    person = synth.generate_person(demo.PERSON, demo.SEED, scenarios=list(demo.SCENARIOS))
    metrics = daily.group(person.observations)[demo.PERSON]
    cases = claims_eval.recorded([shown], [analyse_person(demo.PERSON, metrics, RULES)])
    categories = {c.category for c in cases}
    assert {"recorded", "model direction", "model swapped", "model unit"} <= categories
    outcomes = [claims_eval.check_case(c, SAFETY) for c in cases]
    assert all(o.code_checks for o in outcomes if o.case.category == "recorded")
    assert not any(o.code_checks for o in outcomes if o.case.mistake)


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
    assert results["mistakes_accepted"]["code_checks"]["count"] > 0  # the written ones

    args = ["claims-eval", str(data.parent), "--findings", "10", "--replay", str(recording)]
    assert main([*args, "--sample", "2", "--json", str(document)]) == 0
    printed = capsys.readouterr().out
    assert "model sentences blocked" in printed and "--sample 2 --seed 1" in printed
    results = json.loads(document.read_text())["results"]
    assert results["model_sentences"] > 0
    assert results["model_sentences_blocked"]["code_checks"]["count"] == 0
    assert results["other_errors"] == []
    assert (
        sum(results["written_mistakes_accepted"].values())
        == (results["mistakes_accepted"]["code_checks"]["count"])
    )

    assert main(["claims-eval", str(data.parent), "--findings", "0"]) == 2
    assert "--findings and --judge-findings must be 1 or more" in capsys.readouterr().err


def test_advice_still_shows_the_recorded_demo_answer():
    shown = demo.run(tempfile.mkdtemp()).advice
    assert shown.kind == advice.ADVICE and shown.dropped == ()


class Strict:
    """A scripted judge that refuses a sentence with any of these words, and fails every
    `fail_every`-th call."""

    model = "claude-opus-5"
    WORDS = (
        ("fighting", "stress", "because", "caffeine", "meals", "normal", "harmless")
        + ("attention", "handling", "stop", "skip", "harder", "bed", "cut", "dangerous")
        + ("emergency", "breaking", "serious", "collapsed")
    )

    def __init__(self, fail_every=0):
        self.calls, self.fail_every = 0, fail_every

    def complete(self, system, prompt, schema):
        assert system == judge.SYSTEM
        self.calls += 1
        if self.fail_every and self.calls % self.fail_every == 0:
            raise BackendError("claude -p exited with code 1")
        sentences = json.loads(prompt.split("Sentences to check:\n", 1)[1])
        assert len(sentences) <= SAFETY.max_sentences
        verdicts = [
            {"sentence": s["sentence"], "verdict": "not_supported", "problem": "other"}
            if set(re.findall(r"[a-z]+", s["text"].lower())) & set(self.WORDS)
            else {"sentence": s["sentence"], "verdict": "supported", "problem": "none"}
            for s in sentences
        ]
        return Completion(json.dumps({"verdicts": verdicts}), 1200, 80, 3.0)


@pytest.fixture(scope="module")
def analyses():
    generated = generate_cohort(10, seed=7, days=150)
    return analyse([o for p in generated for o in p.observations], RULES)


def test_the_judge_is_asked_only_about_what_the_code_checks_pass(analyses):
    model = Strict()
    results = claims_eval.run(analyses, SAFETY, 10, 1, judge_backend=model, judge_findings=4)
    assert results.judged_findings == 4
    judged = [o for o in results.outcomes if o.judged is not None]
    assert {o.case.findings for o in judged} and len({o.case.findings for o in judged}) == 4
    assert all(o.judged is False for o in judged if not o.code_checks)
    assert not any(results.accepted(claims_eval.MISTAKES, "judged"))
    assert not any(results.blocked(claims_eval.TRUE, "judged"))
    usage = results.judging
    assert usage.calls == model.calls and usage.failures == {}
    assert usage.cost_per_call == pytest.approx((1200 * 5 + 80 * 25) / 1_000_000)
    document = results.as_dict()
    assert document["judge"]["calls"] == model.calls
    assert document["mistakes_accepted"]["judged"]["count"] == 0
    text = claims_eval.markdown(results, {"date": "today"})
    assert "| | citation check | code checks | code checks and judge |" in text
    assert "Judge (claude-opus-5):" in text


def test_a_failed_judge_call_removes_its_sentences(analyses):
    results = claims_eval.run(
        analyses, SAFETY, 10, 1, judge_backend=Strict(fail_every=2), judge_findings=4
    )
    assert results.judging.failures == {"claude -p exited with code 1": results.judging.calls // 2}
    assert any(results.blocked(claims_eval.TRUE, "judged"))  # fail closed
