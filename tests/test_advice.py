import json
from datetime import date, timedelta

import pytest

from bodybaseline import advice, consent, safety
from bodybaseline import rules as rules_module
from bodybaseline.cli import main
from bodybaseline.findings import analyse_person
from bodybaseline.llm import BackendError, Completion, RecordingBackend, ReplayBackend
from bodybaseline.synth import generate_cohort, generate_person, write_cohort

from .fakes import judge_reply

RULES = rules_module.load()
SAFETY = safety.load()
CONSENT = consent.synthetic(["p001"], date(2026, 1, 5))


class Scripted:
    """A fake model that gives a fixed answer and remembers what it was asked."""

    model = "scripted"

    def __init__(self, answer):
        self.answer = answer if isinstance(answer, str) else json.dumps(answer)
        self.calls = []

    def complete(self, system, prompt, schema):
        if judged := judge_reply(system, prompt):
            return judged
        self.calls.append((system, prompt, schema))
        return Completion(self.answer, input_tokens=900, output_tokens=120, seconds=1.5)


class Failing:
    model = "failing"

    def complete(self, system, prompt, schema):
        if judged := judge_reply(system, prompt):
            return judged
        raise BackendError("API error 529: overloaded")


def person(kinds, person_id="p001"):
    generated = generate_person(person_id, seed=7, scenarios=kinds)
    metrics = {}
    for o in generated.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    return generated, analyse_person(person_id, metrics, RULES)


@pytest.fixture(scope="module")
def ill():
    """A synthetic person at the end of an illness scenario, with one recent finding."""
    generated, analysis = person(["illness_onset"])
    (scenario,) = generated.scenarios
    return analysis, scenario.end


def sentences(*items):
    return {"sentences": [{"text": text, "finding_ids": list(ids)} for text, ids in items]}


def recent_id(ill):
    analysis, as_of = ill
    (finding,) = advice.advise(analysis, RULES, SAFETY, None, as_of).findings
    return finding.id


def test_escalation_never_calls_the_model():
    generated, analysis = person(["very_high_resting_heart_rate"])
    (scenario,) = generated.scenarios
    model = Scripted(sentences(("Rest today.", ["x"])))
    result = advice.advise(analysis, RULES, SAFETY, model, as_of=scenario.end, consent=CONSENT)
    assert result.kind == advice.ESCALATION
    assert result.text == SAFETY.escalation
    assert result.red_flags and model.calls == [] and not result.model_called


def test_no_recent_findings_never_calls_the_model():
    _, analysis = person([])
    model = Scripted(sentences(("Rest today.", ["x"])))
    result = advice.advise(analysis, RULES, SAFETY, model, consent=CONSENT)
    assert result.kind == advice.NO_FINDINGS
    assert result.text == "No lasting change from your usual range in the last 14 days."
    assert model.calls == []


def test_checked_advice_is_shown_with_its_citations(ill):
    analysis, as_of = ill
    fid = recent_id(ill)
    model = Scripted(
        sentences(
            ("Your resting heart rate was 72 bpm against a usual 65 bpm on 2 days.", [fid]),
            ("An easier few days and a regular bedtime may help you recover.", [fid]),
            ("If this goes on or you feel unwell, talk to a doctor.", [fid]),
        )
    )
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, consent=CONSENT)
    assert result.kind == advice.ADVICE
    assert [s.finding_ids for s in result.sentences] == [(fid,)] * 3
    assert result.text.startswith("Your resting heart rate was 72 bpm")
    assert result.dropped == () and result.model == "scripted"
    assert (result.input_tokens, result.output_tokens) == (900, 120)


def test_the_model_sees_findings_and_nothing_about_the_person(ill):
    analysis, as_of = ill
    model = Scripted(sentences(("Rest.", [recent_id(ill)])))
    advice.advise(analysis, RULES, SAFETY, model, as_of, consent=CONSENT)
    ((system, prompt, schema),) = model.calls
    assert analysis.person_id not in prompt and analysis.person_id not in system
    assert recent_id(ill) in prompt and str(as_of) not in prompt
    assert '"status": "ended"' in prompt  # it ended two days before the advice date
    assert "at most 4 sentences" in system
    assert schema is advice.SCHEMA


def test_a_finding_is_ongoing_until_a_later_day_is_scored(ill):
    analysis, as_of = ill
    (finding,) = advice.advise(analysis, RULES, SAFETY, None, as_of).findings
    assert advice.ongoing(finding, analysis.scored, finding.end)
    assert not advice.ongoing(finding, analysis.scored, as_of)


@pytest.mark.parametrize(
    "bad",
    [
        "You may have an infection, so rest.",
        "Melatonin can help you sleep.",
        "There is nothing to worry about.",
    ],
)
def test_forbidden_content_replaces_the_whole_answer(ill, bad):
    analysis, as_of = ill
    fid = recent_id(ill)
    model = Scripted(sentences(("Take it easy for a few days.", [fid]), (bad, [fid])))
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, consent=CONSENT)
    assert result.kind == advice.FALLBACK
    assert result.violations and result.note.startswith("forbidden content")
    assert len(result.dropped) == 2  # the good sentence goes too
    assert result.text.splitlines()[0] == SAFETY.fallback
    assert result.findings[0].summary in result.text
    assert safety.forbidden(result.text, SAFETY) == []


def test_unsupported_sentences_are_removed_and_the_rest_kept(ill):
    analysis, as_of = ill
    fid = recent_id(ill)
    model = Scripted(
        sentences(
            ("Your heart-rate variability was 40 % lower than usual.", [fid]),
            ("Rest more.", []),
            ("Your steps fell.", ["steps_low@2026-02-21"]),
            ("Aim for 9 hours of sleep.", [fid]),
            ("", [fid]),
        )
    )
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, consent=CONSENT)
    assert result.kind == advice.ADVICE
    assert [s.text for s in result.sentences] == [
        "Your heart-rate variability was 40 % lower than usual."
    ]
    assert [d.reason for d in result.dropped] == [
        "cites no finding",
        "cites an unknown finding: steps_low@2026-02-21",
        "numbers not in the cited findings: 9",
        "empty sentence",
    ]


def test_sentences_over_the_limit_are_removed(ill):
    analysis, as_of = ill
    fid = recent_id(ill)
    model = Scripted(sentences(*[(f"Sentence {word}.", [fid]) for word in "abcdef"]))
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, consent=CONSENT)
    assert len(result.sentences) == SAFETY.max_sentences == 4
    assert [d.reason for d in result.dropped] == ["over the limit of 4 sentences"] * 2


@pytest.mark.parametrize(
    ("backend", "note"),
    [
        (None, "no model was configured"),
        (Failing(), "model call failed: API error 529: overloaded"),
        (Scripted("I think you should rest."), "the answer was not the expected JSON"),
        (Scripted({"sentences": [{"text": "Rest."}]}), "the answer was not the expected JSON"),
        (Scripted(sentences(("Rest.", []))), "no sentence passed the checks"),
    ],
)
def test_failures_fall_back_to_the_plain_findings(ill, backend, note):
    analysis, as_of = ill
    result = advice.advise(analysis, RULES, SAFETY, backend, as_of, consent=CONSENT)
    assert result.kind == advice.FALLBACK and result.note == note
    assert result.text == f"{SAFETY.fallback}\n- {result.findings[0].summary}"


def test_the_prompt_does_not_change_while_the_findings_do_not(ill):
    """Days after a finding ended give the same prompt, so one answer can serve them all."""
    analysis, as_of = ill
    prompts = set()
    for offset in range(3, 8):
        model = Scripted(sentences(("Rest.", [recent_id(ill)])))
        advice.advise(analysis, RULES, SAFETY, model, as_of + timedelta(offset), consent=CONSENT)
        prompts.add(model.calls[0][1])
    assert len(prompts) == 1


def test_numbers_are_normalised():
    assert advice.numbers("8,123 steps on 02 days, 6.50 h, between 2026-02-21 and 2026-02-23") == {
        "8123",
        "2",
        "6.5",
        "2026-02-21",
        "2026-02-23",
    }


def test_a_date_does_not_support_a_loose_number():
    assert "9" not in advice.numbers("on 3 days between 2026-04-09 and 2026-04-11")


def test_only_data_up_to_the_advice_date_is_used(ill):
    analysis, as_of = ill
    early = as_of - timedelta(3)
    result = advice.advise(analysis, RULES, SAFETY, None, early)
    assert result.as_of == early
    assert all(f.confirmed_on <= early and f.end <= early for f in result.findings)


def test_fallback_text_is_safe_for_every_finding_of_a_cohort():
    """The fallback shows finding summaries as they are, so they must pass the rules too."""
    summaries = [
        finding.summary
        for generated in generate_cohort(40, seed=3, days=150)
        for finding in analyse_person(
            generated.person_id, _metrics(generated.observations), RULES
        ).findings
    ]
    assert len(summaries) > 20
    assert [s for s in summaries if safety.forbidden(s, SAFETY)] == []


def _metrics(observations):
    out = {}
    for o in observations:
        out.setdefault(o.metric, {})[o.day] = o
    return out


def test_recorded_advice_replays_offline(tmp_path, ill):
    analysis, as_of = ill
    path = tmp_path / "advice.jsonl"
    live = Scripted(sentences(("Rest for a few days.", [recent_id(ill)])))
    first = advice.advise(
        analysis, RULES, SAFETY, RecordingBackend(live, path), as_of, consent=CONSENT
    )
    again = advice.advise(analysis, RULES, SAFETY, ReplayBackend(path), as_of, consent=CONSENT)
    assert again == first and again.kind == advice.ADVICE


def test_advise_command(tmp_path, capsys):
    people = [generate_person("p001", seed=7, scenarios=["illness_onset"])]
    data, _ = write_cohort(people, tmp_path / "ill", seed=7)
    (scenario,) = people[0].scenarios
    as_of = ["--as-of", str(scenario.end)]

    # Without a model: the plain findings, which also give the id to cite.
    assert main(["advise", str(data), *as_of, "--json", str(tmp_path / "a.json")]) == 0
    out = capsys.readouterr().out
    assert "advice as of 2026-02-25: fallback" in out and "note: no model was configured" in out
    (finding,) = json.loads((tmp_path / "a.json").read_text())["findings"]
    fid = finding["id"]
    assert finding["evidence"] and finding["summary"]

    # Record a scripted answer, then replay it through the command.
    recording = tmp_path / "rec.jsonl"
    analysis = analyse_person("p001", _metrics(people[0].observations), RULES)
    model = Scripted(sentences(("Rest for a few days.", [fid]), ("Aim for 9 h.", [fid])))
    advice.advise(
        analysis, RULES, SAFETY, RecordingBackend(model, recording), scenario.end, consent=CONSENT
    )
    args = ["advise", str(data), *as_of, "--replay", str(recording)]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "fallback" in out and "no consent in force for model advice (give the consent" in out

    assert main([*args, "--consent", str(data.parent / "consent.json")]) == 0
    out = capsys.readouterr().out
    assert "advice as of 2026-02-25: advice" in out
    assert "consent: given 2026-01-05T00:00:00+00:00, text synthetic" in out
    assert f"Rest for a few days.  [{fid}]" in out
    assert "'Aim for 9 h.': numbers not in the cited findings: 9" in out


def test_advise_command_rejects_mixed_model_options(tmp_path, capsys):
    data, _ = write_cohort([generate_person("p001", seed=7, scenarios=[])], tmp_path, seed=7)
    assert main(["advise", str(data), "--replay", "x.jsonl", "--backend", "api"]) == 2
    assert "--replay takes --backend and --record together" in capsys.readouterr().err
