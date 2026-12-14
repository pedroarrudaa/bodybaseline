import json
from datetime import UTC, date, datetime, timedelta

import pytest

from bodybaseline import advice, consent, report, safety
from bodybaseline import rules as rules_module
from bodybaseline.consent import GIVEN, WITHDRAWN, ConsentError, Event, in_force
from bodybaseline.findings import analyse_person
from bodybaseline.llm import Completion
from bodybaseline.synth import generate_person, write_cohort

from .fakes import judge_reply

RULES = rules_module.load()
SAFETY = safety.load()
NOW = datetime.now(UTC)


def at(days_ago: float) -> datetime:
    return NOW - timedelta(days=days_ago)


def given(days_ago: float, person: str = "p001", **fields) -> Event:
    return Event(person, GIVEN, at(days_ago), text_version="v1", **fields)


def withdrawn(days_ago: float, person: str = "p001") -> Event:
    return Event(person, WITHDRAWN, at(days_ago))


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([], None),
        ([given(10)], 0),
        ([given(10), withdrawn(5)], None),
        ([given(10), withdrawn(5), given(2)], 2),
        ([given(10), given(-1)], 0),  # an event after the moment of the check does not count
        ([given(-1)], None),
        ([given(10), withdrawn(10)], None),  # at the same moment, the withdrawal counts
        ([given(10, person="p002")], None),
        ([given(10, purpose="research")], None),
        ([given(10), withdrawn(5, person="p002")], 0),
    ],
)
def test_the_consent_in_force_is_the_latest_event_for_this_person_and_purpose(events, expected):
    found = in_force(events, "p001", NOW)
    assert found is (None if expected is None else events[expected])


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"at": datetime(2026, 1, 5, 9, 30)}, "UTC offset"),
        ({"text_version": ""}, "text_version"),
        ({"action": "maybe"}, "action must be"),
        ({"person_id": ""}, "person_id is empty"),
    ],
)
def test_an_event_must_be_complete(fields, message):
    values = {"person_id": "p001", "action": GIVEN, "at": NOW, "text_version": "v1"} | fields
    with pytest.raises(ValueError, match=message):
        Event(**values)


def test_round_trip_and_events_of_other_purposes(tmp_path):
    path = tmp_path / "consent.json"
    events = [given(10), withdrawn(5), given(8, person="p002", purpose="research")]
    consent.write(events, path)
    assert consent.read(path) == events


BASE = {"person_id": "p1", "purpose": "model_advice", "action": "given", "text_version": "v1"}


@pytest.mark.parametrize(
    ("event", "message"),
    [
        ({"person_id": None, "at": "2026-01-05T09:30:00+00:00"}, "no person_id"),
        ({"at": "yesterday"}, "at must be a time"),
        ({"at": "2026-01-05T09:30:00"}, "UTC offset"),
        ({"at": "2026-01-05T09:30:00Z", "text_version": None}, "text_version"),
    ],
)
def test_a_bad_file_names_the_event(tmp_path, event, message):
    record = {k: v for k, v in (BASE | event).items() if v is not None}
    path = tmp_path / "consent.json"
    path.write_text(json.dumps({"schema": consent.SCHEMA, "events": [record]}))
    with pytest.raises(ConsentError, match=rf"consent.json: event 0: .*{message}"):
        consent.read(path)


class Model:
    """A fake model that remembers whether it was asked."""

    model = "fake"

    def __init__(self, fid: str):
        self.calls = 0
        answer = {"sentences": [{"text": "Rest for a few days.", "finding_ids": [fid]}]}
        self.answer = json.dumps(answer)

    def complete(self, system, prompt, schema):
        if judged := judge_reply(system, prompt):
            return judged
        self.calls += 1
        return Completion(self.answer, 10, 5, 0.1)


@pytest.fixture(scope="module")
def ill():
    """A synthetic person on the last day of an illness, with one recent finding."""
    generated = generate_person("p001", seed=7, scenarios=["illness_onset"])
    metrics = {}
    for o in generated.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    (scenario,) = generated.scenarios
    analysis = analyse_person("p001", metrics, RULES)
    (finding,) = advice.advise(analysis, RULES, SAFETY, None, scenario.end).findings
    return analysis, scenario.end, finding.id, metrics


@pytest.mark.parametrize(
    "events",
    [[], [given(10), withdrawn(5)], [given(10, person="p002")], [given(-1)]],
    ids=["none", "withdrawn", "another person's", "given later"],
)
def test_without_consent_no_model_is_asked(ill, events):
    analysis, as_of, fid, metrics = ill
    model = Model(fid)
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, events)
    assert model.calls == 0
    assert result.kind == advice.FALLBACK and result.note == advice.NO_CONSENT
    assert result.as_dict()["consent"] is None and result.as_dict()["model"] == ""
    assert fid in {f.id for f in result.findings}  # the person still gets the plain summaries


def test_consent_is_checked_at_the_call_not_on_the_advice_day(ill):
    """Advice about a day in February, asked for today: consent given then and withdrawn since
    does not let a model be asked."""
    analysis, as_of, fid, metrics = ill
    then = datetime.combine(as_of, datetime.min.time(), UTC) - timedelta(days=30)
    events = [Event("p001", GIVEN, then, "v1"), withdrawn(1)]
    model = Model(fid)
    assert advice.advise(analysis, RULES, SAFETY, model, as_of, events).note == advice.NO_CONSENT
    assert model.calls == 0


def test_with_consent_the_answer_names_it(ill):
    analysis, as_of, fid, metrics = ill
    events = [given(10), withdrawn(5), given(2, person="p001")]
    model = Model(fid)
    result = advice.advise(analysis, RULES, SAFETY, model, as_of, events)
    assert model.calls == 1 and result.kind == advice.ADVICE
    assert result.as_dict()["consent"] == {"given_at": at(2).isoformat(), "text_version": "v1"}


def test_the_report_shows_the_consent_step(ill):
    analysis, as_of, fid, metrics = ill
    refused = advice.advise(analysis, RULES, SAFETY, Model(fid), as_of)
    page = " ".join(report.render(analysis, metrics, RULES, SAFETY, refused).split())
    assert "because the person has no consent in force for model advice" in page
    assert "No consent in force at the time of the call, so no model was asked" in page
    asked = advice.advise(analysis, RULES, SAFETY, Model(fid), as_of, [given(2)])
    page = " ".join(report.render(analysis, metrics, RULES, SAFETY, asked).split())
    assert f"Asked on the consent given {at(2).date()} (text v1)" in page


def test_synth_writes_a_consent_marked_synthetic(tmp_path):
    people = [generate_person(p, seed=7, days=30, scenarios=[]) for p in ("p001", "p002")]
    write_cohort(people, tmp_path, seed=7)
    events = consent.read(tmp_path / "consent.json")
    assert [(e.person_id, e.action, e.text_version) for e in events] == [
        ("p001", GIVEN, consent.SYNTHETIC),
        ("p002", GIVEN, consent.SYNTHETIC),
    ]
    assert all(e.at.date() == date(2026, 1, 5) for e in events)
