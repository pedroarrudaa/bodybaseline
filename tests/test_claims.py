import dataclasses
import json
from datetime import date

import pytest

from bodybaseline import advice, claims, consent, safety
from bodybaseline import rules as rules_module
from bodybaseline.daily import Metric
from bodybaseline.findings import Described, Finding, analyse_person, summarize
from bodybaseline.llm import Completion
from bodybaseline.synth import generate_person

from .fakes import judge_reply

RULES = rules_module.load()
SAFETY = safety.load()
RHR, HRV, SLEEP, STEPS = (
    Metric.RESTING_HEART_RATE,
    Metric.HRV_RMSSD,
    Metric.SLEEP_DURATION,
    Metric.STEPS,
)


def finding(fid, description, described, days, start, end=None):
    """A finding written the way the analysis writes one: its summary comes from `described`."""
    end = end or start
    summary = summarize(description, days, start, end, described)
    metrics = tuple(d.metric for d in described)
    return Finding(
        fid, "p001", "pattern", metrics, "", start, end, end, days, 2.0, (), summary, described
    )


STRAIN = finding(
    "recovery_strain@2026-02-23",
    "resting heart rate above and heart-rate variability below the usual range together",
    (Described(RHR, 72, 66, "linear"), Described(HRV, 51, 79, "log")),
    2,
    date(2026, 2, 23),
    date(2026, 2, 24),
)
STEPS_LOW = finding(
    "steps_low@2026-02-21",
    "steps below the usual range",
    (Described(STEPS, 2441, 5690, "log"),),
    3,
    date(2026, 2, 21),
    date(2026, 2, 23),
)
SLEEP_LOW = finding(
    "sleep_duration_low@2026-03-13",
    "sleep duration below the usual range, averaged over 7 days,",
    (Described(SLEEP, 364, 417, "linear"),),
    16,
    date(2026, 3, 13),
    date(2026, 3, 28),
)


def test_the_summaries_read_as_the_analysis_writes_them():
    assert STRAIN.summary == (
        "Resting heart rate above and heart-rate variability below the usual range together on 2 "
        "days between 2026-02-23 and 2026-02-24: resting heart rate 72 bpm on average against a "
        "usual 66 bpm (6 bpm higher); heart-rate variability 51 ms on average against a usual "
        "79 ms (35 % lower)."
    )
    assert SLEEP_LOW.summary.endswith(
        ": 6 h 04 min on average against a usual 6 h 57 min (53 min less)."
    )


def test_facts_do_not_depend_on_the_summary_wording():
    reworded = dataclasses.replace(STRAIN, summary="Something changed.")
    assert claims.facts([reworded]) == claims.facts([STRAIN])


def test_facts_are_read_from_the_described_metrics():
    known = claims.facts([STRAIN, STEPS_LOW, SLEEP_LOW])
    assert known[RHR].directions == {claims.UP} and known[RHR].usual == {"66"}
    assert known[RHR].numbers == {"72", "66", "6"}
    assert known[HRV].directions == {claims.DOWN} and known[HRV].numbers == {"51", "79", "35"}
    assert known[STEPS].usual == {"5690"}
    assert "417 min" in known[SLEEP].usual and "364 min" in known[SLEEP].numbers


@pytest.mark.parametrize(
    "text",
    [
        "Your resting heart rate ran above your usual range at 72 bpm on average against a usual "
        "66 bpm (6 bpm higher) while your heart-rate variability ran below it at 51 ms on average "
        "against a usual 79 ms (35 % lower), and this has also ended.",
        "Your resting heart rate rose to 72 bpm, against a usual 66 bpm.",
        "Your heart-rate variability fell to 51 ms, 35 % lower than your usual 79 ms.",
        "A higher resting heart rate and a lower HRV appeared together.",
        "Your resting heart rate was higher than usual and has since come back down.",
        "Talk to a doctor if your resting heart rate drops below your usual range.",
        "An easier few days, with light movement and rest, may help your heart rate settle.",
    ],
)
def test_true_sentences_have_no_problem(text):
    assert claims.problems(text, [STRAIN], ongoing=set()) == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (
            "Your resting heart rate dropped to 72 bpm against a usual 66 bpm.",
            "says resting heart rate went down; it rose",
        ),
        (
            "Your heart-rate variability rose to 51 ms against a usual 79 ms.",
            "says heart-rate variability went up; it fell",
        ),
        (
            "Your resting heart rate ran at 66 bpm on average against a usual 72 bpm.",
            "72 bpm is called the usual resting heart rate, which it is not",
        ),
        (
            "Your heart-rate variability ran at 72 ms against a usual 66 ms.",
            "72 ms is not a heart-rate variability number in the cited findings",
        ),
        (
            "Your resting heart rate ran at 72 ms on average.",
            "72 ms is a heart-rate variability unit, said of resting heart rate",
        ),
        (
            "Your sleep was below your usual range.",
            "says sleep duration changed, which no cited finding covers",
        ),
        (
            "You slept 6 h 04 min a night against a usual 6 h 57 min.",
            "6 h 04 min is given for sleep duration, which no cited finding covers",
        ),
    ],
)
def test_contradicted_claims_are_found(text, problem):
    assert problem in claims.problems(text, [STRAIN], ongoing=set())


def test_a_word_of_direction_counts_only_beside_a_number_or_the_usual_level():
    cited = [STEPS_LOW]
    assert claims.problems("Build your walking back up gently.", cited) == []
    assert claims.problems("Take small steps up the hill.", cited) == []
    wrong = "You walked more than usual, at 2,441 steps against a usual 5,690."
    assert claims.problems(wrong, cited) == ["says steps went up; it fell"]


def test_a_word_just_before_the_metric_is_a_claim():
    assert claims.problems("Your low step count lasted 3 days.", [STEPS_LOW]) == []
    assert claims.problems("A regular bedtime may help you fall asleep.", [STEPS_LOW]) == []
    assert claims.problems("A rise in your steps lasted 3 days.", [STEPS_LOW]) == [
        "says steps went up; it fell"
    ]


def test_a_sleep_duration_is_one_value():
    cited = [SLEEP_LOW]
    true = "You slept 6 h 04 min on average against a usual 6 h 57 min (53 min less)."
    assert claims.problems(true, cited) == []
    swapped = "You slept 6 h 57 min on average against a usual 6 h 04 min."
    assert claims.problems(swapped, cited) == [
        "6 h 04 min is called the usual sleep duration, which it is not"
    ]


def test_what_a_sentence_says_about_the_change_going_on_is_checked():
    ended, ongoing = set(), {STRAIN.id}
    goes_on = "This change in your heart rate is still going on."
    has_ended = "This change has now ended."
    assert claims.problems(goes_on, [STRAIN], ended) == [
        "says the change goes on; every cited finding has ended"
    ]
    assert claims.problems(goes_on, [STRAIN], ongoing) == []
    assert claims.problems(has_ended, [STRAIN], ongoing) == [
        "says the change has ended; every cited finding is ongoing"
    ]
    assert claims.problems(has_ended, [STRAIN], ended) == []
    assert claims.problems("It has not ended yet.", [STRAIN], ongoing) == []
    assert claims.problems(goes_on, [STRAIN], None) == []  # not checked without the status


def test_with_findings_in_both_states_a_status_is_held_to_the_finding_it_names():
    both, steps_on = [STRAIN, STEPS_LOW], {STEPS_LOW.id}
    # Named by a metric only one of them has.
    assert claims.problems("Your lower step count continues.", both, steps_on) == []
    assert claims.problems("The change in your heart rate is still going on.", both, steps_on) == [
        f"says the change in {STRAIN.id} goes on; it has ended"
    ]
    # Named by a date only one of them has.
    text = "The stretch between 2026-02-23 and 2026-02-24 has already ended."
    assert claims.problems(text, both, {STRAIN.id}) == [
        f"says the change in {STRAIN.id} has ended; it is ongoing"
    ]
    # Named by nothing: left to the judge.
    assert claims.problems("This change is still going on.", both, steps_on) == []


def test_a_direction_word_before_the_next_metric_belongs_to_it():
    text = "A higher resting heart rate and lower heart-rate variability appeared together."
    assert claims.problems(text, [STRAIN], set()) == []
    wrong = "Your resting heart rate rose above your usual range, then dropped to 72 bpm."
    assert claims.problems(wrong, [STRAIN], set()) == ["says resting heart rate went down; it rose"]


def test_the_check_removes_a_contradicted_sentence():
    answer = json.dumps(
        {
            "sentences": [
                {"text": "Your steps rose to 2,441 steps.", "finding_ids": [STEPS_LOW.id]},
                {"text": "Light movement may help.", "finding_ids": [STEPS_LOW.id]},
            ]
        }
    )
    checked = advice.check(answer, [STEPS_LOW], SAFETY, ongoing=set())
    assert [s.text for s in checked.kept] == ["Light movement may help."]
    (dropped,) = checked.dropped
    assert dropped.reason == f"{advice.CONTRADICTED}: says steps went up; it fell"


class Saying:
    """A fake model that says the first finding it is given is still going on."""

    model = "saying"

    def complete(self, system, prompt, schema):
        if judged := judge_reply(system, prompt):
            return judged
        first = json.loads(prompt.split("\n", 1)[1])[0]["id"]
        items = [
            {"text": "This change is still going on.", "finding_ids": [first]},
            {"text": "An easier few days may help.", "finding_ids": [first]},
        ]
        return Completion(json.dumps({"sentences": items}), 900, 100, 1.0)


def test_advise_checks_the_status_of_each_finding():
    generated = generate_person("p001", seed=7, scenarios=["illness_onset"])
    metrics = {}
    for o in generated.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    analysis = analyse_person("p001", metrics, RULES)
    (scenario,) = generated.scenarios
    events = consent.synthetic(["p001"], date(2026, 1, 5))
    result = advice.advise(analysis, RULES, SAFETY, Saying(), scenario.end, events)
    # The finding ended two days before the advice date, so the first sentence is removed.
    assert [s.text for s in result.sentences] == ["An easier few days may help."]
    assert result.dropped[0].reason.startswith(advice.CONTRADICTED)
