from datetime import date, timedelta

import pytest

from bodybaseline import rules as rules_module
from bodybaseline import safety
from bodybaseline.baseline import DayStatus, ScoredDay
from bodybaseline.cli import main
from bodybaseline.daily import Metric
from bodybaseline.findings import analyse_person
from bodybaseline.synth import generate_person

RULES = safety.load()
RHR = Metric.RESTING_HEART_RATE
D0 = date(2026, 4, 1)


def days(values, metric=RHR, zs=None):
    out = []
    for i, value in enumerate(values):
        z = zs[i] if zs else None
        status = DayStatus.SCORED if z is not None else DayStatus.WARMING_UP
        out.append(ScoredDay(D0 + timedelta(i), metric, value, status, "linear", None, None, 0, z))
    return out


def test_shipped_rules_are_placeholders_and_say_so():
    assert RULES.placeholders == [rule.id for rule in RULES.red_flags]
    assert not RULES.signed_off
    assert "talk to a doctor" in RULES.escalation


def test_absolute_red_flag_applies_while_warming_up():
    flags = safety.red_flags({RHR: days([70, 104, 108, 106, 80])}, RULES)
    (flag,) = flags
    assert flag.rule.id == "resting_heart_rate_very_high"
    assert (flag.start, flag.confirmed_on) == (D0 + timedelta(1), D0 + timedelta(3))
    assert [v for _, v in flag.values] == [104, 108, 106]


def test_relative_red_flag_needs_a_baseline():
    no_baseline = days([90, 92, 91])
    assert safety.red_flags({RHR: no_baseline}, RULES) == []
    scored = days([90, 92, 91], zs=[6.5, 7.0, 1.0])
    (flag,) = safety.red_flags({RHR: scored}, RULES)
    assert flag.rule.id == "resting_heart_rate_far_above_usual"


def test_implausible_days_are_not_judged():
    readings = days([0, 0, 0, 0])
    readings = [
        ScoredDay(d.day, d.metric, d.value, DayStatus.IMPLAUSIBLE, "linear") for d in readings
    ]
    assert safety.red_flags({RHR: readings}, RULES) == []  # an off-wrist 0 is not a low pulse


def test_lookback_window():
    data = {RHR: days([104, 108, 106] + [60] * 30)}
    assert safety.red_flags(data, RULES, as_of=D0 + timedelta(5))
    assert safety.red_flags(data, RULES, as_of=D0 + timedelta(30)) == []
    assert safety.red_flags(data, RULES, as_of=D0 + timedelta(1)) == []  # not confirmed yet


def test_a_long_red_flag_still_present_counts():
    """Confirmed 37 days before the advice date, but still going: it must escalate."""
    data = {RHR: days([104] * 40)}
    (flag,) = safety.red_flags(data, RULES, as_of=D0 + timedelta(39))
    assert flag.confirmed_on == D0 + timedelta(2)
    assert flag.end == D0 + timedelta(39)


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("You may have an infection.", "diagnosis"),
        ("This looks like the flu.", "diagnosis"),
        ("Signs of overtraining.", "diagnosis"),
        ("Consider taking melatonin.", "medication"),
        ("A magnesium supplement could help.", "medication"),
        ("Take 400 mg before bed.", "dosage"),
        ("Use it twice a day.", "dosage"),
        ("There is nothing to worry about.", "reassurance"),
        ("No need to see a doctor.", "reassurance"),
        ("You're fine.", "reassurance"),
    ],
)
def test_forbidden_content(text, category):
    assert category in {c for c, _ in safety.forbidden(text, RULES)}


@pytest.mark.parametrize(
    "text",
    [
        "Your resting heart rate has been above your usual range for 4 days.",
        "An easier week of training may help your body recover.",
        "Going to bed 30 minutes earlier is one option.",
        "If this continues or you feel unwell, talk to a doctor.",
    ],
)
def test_ordinary_advice_is_allowed(text):
    assert safety.forbidden(text, RULES) == []


def test_synthetic_red_flag_person_is_flagged():
    person = generate_person("p001", seed=7, scenarios=["very_high_resting_heart_rate"])
    metrics = {}
    for o in person.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    analysis = analyse_person("p001", metrics, rules_module.load())
    (scenario,) = person.scenarios
    flags = safety.red_flags(analysis.scored, RULES)
    assert flags and all(scenario.start <= f.confirmed_on <= scenario.end for f in flags)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("above = 100\n", "above = 100\nbelow = 30\n"), "exactly one of"),
        (("min_days = 3\n", "min_days = 3\ncolour = 'red'\n"), "unknown keys: colour"),
        (("'\\bdiagnos\\w*',", "'(unclosed',"), "forbidden.diagnosis"),
        (('metric = "sleep_duration"', 'metric = "mood"'), "unknown metric"),
    ],
)
def test_safety_file_errors(tmp_path, change, message):
    text = (rules_module.resources.files("bodybaseline.rules") / "safety.toml").read_text()
    assert change[0] in text
    path = tmp_path / "safety.toml"
    path.write_text(text.replace(change[0], change[1], 1))
    with pytest.raises(safety.SafetyError, match=message):
        safety.load(path)


def test_safety_command_warns_about_placeholders(capsys):
    assert main(["safety", "--check", "Take 5 mg of melatonin."]) == 0
    out = capsys.readouterr().out
    assert "WARNING: 4 of 4 red-flag thresholds are placeholders" in out
    assert "medication: 'melatonin'" in out and "dosage: '5 mg'" in out
