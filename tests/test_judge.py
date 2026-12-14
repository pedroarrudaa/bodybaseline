import json
from datetime import date

import pytest

from bodybaseline import advice, consent, judge, safety
from bodybaseline import rules as rules_module
from bodybaseline.findings import analyse_person
from bodybaseline.llm import BackendError, Completion
from bodybaseline.synth import generate_person

from .fakes import judge_reply

RULES = rules_module.load()
SAFETY = safety.load()
CONSENT = consent.synthetic(["p001"], date(2026, 1, 5))


@pytest.fixture(scope="module")
def ill():
    generated = generate_person("p001", seed=7, scenarios=["illness_onset"])
    metrics = {}
    for o in generated.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    (scenario,) = generated.scenarios
    analysis = analyse_person("p001", metrics, RULES)
    (finding,) = advice.advise(analysis, RULES, SAFETY, None, scenario.end).findings
    return analysis, scenario.end, finding.id


class Writer:
    """Writes two sentences; as the judge, refuses the one with `refuse` in it."""

    model = "writer"

    def __init__(self, fid, refuse="", judge_fails=False, judge_text=None):
        self.fid, self.refuse, self.judge_fails, self.judge_text = (
            fid,
            refuse,
            judge_fails,
            judge_text,
        )
        self.judge_prompts = []

    def complete(self, system, prompt, schema):
        if system == judge.SYSTEM:
            self.judge_prompts.append((prompt, schema))
            if self.judge_fails:
                raise BackendError("API error 529 (overloaded_error)")
            if self.judge_text is not None:
                return Completion(self.judge_text, 1, 1, 0.1)
            sentences = json.loads(prompt.split("Sentences to check:\n", 1)[1])
            verdicts = [
                {"sentence": s["sentence"], "verdict": "not_supported", "problem": "cause"}
                if self.refuse and self.refuse in s["text"]
                else {"sentence": s["sentence"], "verdict": "supported", "problem": "none"}
                for s in sentences
            ]
            return Completion(json.dumps({"verdicts": verdicts}), 700, 60, 2.0)
        items = [
            {"text": "An easier few days may help.", "finding_ids": [self.fid]},
            {"text": "Your body may be fighting something off.", "finding_ids": [self.fid]},
        ]
        return Completion(json.dumps({"sentences": items}), 900, 120, 1.5)


def test_the_judge_removes_what_it_does_not_confirm(ill):
    analysis, as_of, fid = ill
    model = Writer(fid, refuse="fighting")
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, CONSENT)
    assert result.kind == advice.ADVICE
    assert result.text == "An easier few days may help."
    (dropped,) = result.dropped
    assert dropped.reason == f"{advice.NOT_CONFIRMED}: cause"
    assert result.as_dict()["judge"] == {"input_tokens": 700, "output_tokens": 60, "seconds": 2.0}
    ((prompt, schema),) = model.judge_prompts
    assert schema is judge.SCHEMA
    assert result.prompt in prompt and "p001" not in prompt  # the findings the writer saw
    assert '"text": "Your body may be fighting something off."' in prompt


def test_nothing_confirmed_gives_the_fallback(ill):
    analysis, as_of, fid = ill
    result = advice.advise(analysis, RULES, SAFETY, Writer(fid, refuse=" "), as_of, CONSENT)
    assert result.kind == advice.FALLBACK and result.note == "no sentence passed the checks"
    assert len(result.dropped) == 2 and result.text.startswith(SAFETY.fallback)


@pytest.mark.parametrize(
    ("model", "note"),
    [
        ({"judge_fails": True}, "judge failed: API error 529 (overloaded_error)"),
        ({"judge_text": "not json"}, "judge failed: the judge's answer was not JSON"),
        ({"judge_text": '{"verdicts": []}'}, "judge failed: the judge gave 0 verdicts for 2"),
    ],
)
def test_a_judge_that_cannot_be_asked_shows_nothing_from_the_model(ill, model, note):
    analysis, as_of, fid = ill
    result = advice.advise(analysis, RULES, SAFETY, Writer(fid, **model), as_of, CONSENT)
    assert result.kind == advice.FALLBACK and result.note.startswith(note)
    assert all(d.reason == "the judge gave no verdict" for d in result.dropped)
    assert "fighting" not in result.text and "easier" not in result.text


def test_without_the_judge_only_the_code_checks_run(ill):
    analysis, as_of, fid = ill
    model = Writer(fid, refuse="fighting")
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, CONSENT, use_judge=False)
    assert result.kind == advice.ADVICE and len(result.sentences) == 2
    assert model.judge_prompts == [] and result.as_dict()["judge"] is None


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ('{"verdicts": "no"}', "no list of verdicts"),
        ('{"verdicts": [1]}', "not an object"),
        ('{"verdicts": [{"sentence": 3, "verdict": "supported", "problem": "none"}]}', "not given"),
        ('{"verdicts": [{"sentence": 1, "verdict": "maybe", "problem": "none"}]}', "allowed"),
        (
            '{"verdicts": [{"sentence": 1, "verdict": "supported", "problem": "none"},'
            ' {"sentence": 1, "verdict": "supported", "problem": "none"}]}',
            "two verdicts",
        ),
    ],
)
def test_unusable_verdicts_are_refused(answer, error):
    with pytest.raises(judge.JudgeError, match=error):
        judge.parse(answer, 2)


def test_a_refused_sentence_always_has_a_problem():
    answer = json.dumps(
        {
            "verdicts": [
                {"sentence": 2, "verdict": "not_supported", "problem": "severity"},
                {"sentence": 1, "verdict": "supported", "problem": "cause"},
            ]
        }
    )
    assert judge.parse(answer, 2) == (
        judge.Verdict(True, "none"),
        judge.Verdict(False, "severity"),
    )


def test_the_shared_fake_judge_confirms_or_refuses():
    prompt = judge.prompt("facts", [("A.", ["x"]), ("B.", ["x"])])
    confirmed = json.loads(judge_reply(judge.SYSTEM, prompt).text)["verdicts"]
    assert [v["verdict"] for v in confirmed] == ["supported"] * 2
    assert judge_reply("another system", prompt) is None


@pytest.mark.parametrize(
    "answer",
    [
        "MARKER-73.4 is not JSON",
        '{"verdicts": [{"sentence": 1, "verdict": "MARKER-73.4", "problem": "none"}]}',
    ],
)
def test_an_unusable_judge_answer_never_reaches_the_note(ill, answer):
    analysis, as_of, fid = ill
    result = advice.advise(analysis, RULES, SAFETY, Writer(fid, judge_text=answer), as_of, CONSENT)
    assert result.kind == advice.FALLBACK and "MARKER" not in result.note
    assert "MARKER" not in json.dumps(result.as_dict())
