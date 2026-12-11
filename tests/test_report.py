from datetime import date

from bodybaseline import advice, safety
from bodybaseline import rules as rules_module
from bodybaseline.advice import ADVICE, NO_FINDINGS, Advice, Dropped, Sentence
from bodybaseline.cli import main
from bodybaseline.daily import Metric
from bodybaseline.findings import analyse_person
from bodybaseline.report import _day_ticks, _ticks, render
from bodybaseline.synth import Truth, generate_person

RULES = rules_module.load()
SAFETY = safety.load()


def person_data(person):
    metrics = {}
    for o in person.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    return metrics


def setup(person_id="p001", scenarios=("illness_onset", "device_swap"), days=180):
    person = generate_person(person_id, seed=7, scenarios=list(scenarios), days=days)
    metrics = person_data(person)
    truth = Truth(person.start, person.days, tuple(person.scenarios))
    return person, metrics, analyse_person(person_id, metrics, RULES), truth


def test_report_shows_the_decision_findings_charts_and_payload():
    person, metrics, analysis, truth = setup()
    illness = next(s for s in person.scenarios if s.kind == "illness_onset")
    shown = advice.advise(analysis, RULES, SAFETY, None, illness.end)
    page = render(analysis, metrics, RULES, SAFETY, shown, truth)
    assert page.startswith("<!DOCTYPE html>")
    text = " ".join(page.split())
    assert "Not a medical device." in text and "Only data up to 25 Feb 2026 is used." in text
    # No model was given, so the decision is the fallback, made at the model step.
    assert "&#9888; Fallback" in page and "no model was configured" in page
    assert "<li class='step decided warning'><span class='label'>Model</span>" in page
    for finding in shown.findings:
        assert finding.id in page
    assert page.count("<div class='chart'>") == 4 and page.count("Table view") == 4
    assert "class='evidence'" in page and "truth: illness onset" in page
    # The device swap comes months later: nothing after the report's day is drawn.
    assert "new device" not in page and "truth: device swap" not in page
    assert "&quot;kind&quot;: &quot;fallback&quot;" in page  # the JSON a product receives
    assert "http://" not in page and "https://" not in page  # works offline


def test_a_wider_window_shows_the_whole_history():
    _, metrics, analysis, truth = setup()
    shown = advice.advise(analysis, RULES, SAFETY, None)
    page = render(analysis, metrics, RULES, SAFETY, shown, truth, window_days=365)
    assert "new device: synthetic-watch-" in page and "truth: device swap" in page
    assert "Earlier findings, before the last 14 days" in page


def test_checked_advice_links_each_sentence_to_its_findings():
    _, metrics, analysis, _ = setup(scenarios=["illness_onset"])
    last = analysis.findings[-1]
    shown = Advice(
        person_id="p001",
        as_of=last.end,
        kind=ADVICE,
        text="Rest for a few days.",
        findings=(last,),
        sentences=(Sentence("Rest for a few days.", (last.id,)),),
        dropped=(Dropped("Aim for 9 h.", (last.id,), "numbers not in the cited findings: 9"),),
        model="claude-opus-5",
    )
    page = render(analysis, metrics, RULES, SAFETY, shown)
    number = page.split("<div class='card finding' id='", 1)[1].split("'", 1)[0]
    assert f"Rest for a few days.<a class='cite' href='#{number}'" in page
    assert "1 of 2 sentences kept" in page and "claude-opus-5" in page
    assert "Removed by the checks (1)" in page and "numbers not in the cited findings" in page


def test_a_red_flag_decides_before_anything_else():
    _, metrics, analysis, truth = setup(scenarios=["very_high_resting_heart_rate"])
    shown = advice.advise(analysis, RULES, SAFETY, None, date(2026, 2, 25))
    assert shown.kind == advice.ESCALATION
    page = render(analysis, metrics, RULES, SAFETY, shown, truth)
    assert "&#9888; Escalate" in page and "&#9888; Red flag" in page
    assert page.count("<span class='result'>Not reached</span>") == 3
    assert SAFETY.escalation.split(".")[0] in page


def test_no_change():
    _, metrics, analysis, _ = setup("p002", scenarios=[], days=60)
    shown = Advice("p002", date(2026, 3, 5), NO_FINDINGS, SAFETY.no_findings)
    page = render(analysis, metrics, RULES, SAFETY, shown)
    assert "No change" in page and "No finding in the last 14 days." in page
    assert "class='truth'" not in page


def test_untrusted_text_is_escaped():
    _, metrics, _, _ = setup("p003", scenarios=[], days=40)
    analysis = analyse_person("</script><b>x", metrics, RULES)
    shown = advice.advise(analysis, RULES, SAFETY, None)
    page = render(analysis, metrics, RULES, SAFETY, shown)
    assert "</script><b>x" not in page
    assert "&lt;/script&gt;&lt;b&gt;x" in page


def test_ticks_are_round():
    assert _ticks(52.3, 77.9) == [50, 55, 60, 65, 70, 75, 80]
    assert _ticks(5.5, 10.2) == [5, 6, 7, 8, 9, 10, 11]
    assert _ticks(1200, 14800) == [0, 2500, 5000, 7500, 10000, 12500, 15000]


def test_day_ticks():
    weeks = _day_ticks(date(2026, 1, 1), date(2026, 2, 25))
    assert weeks[0] == (date(2026, 1, 5), "5 Jan") and all(d.weekday() == 0 for d, _ in weeks)
    months = _day_ticks(date(2026, 1, 5), date(2026, 7, 3))
    assert [label for _, label in months] == ["Feb", "Mar", "Apr", "May", "Jun", "Jul"]


def test_report_command(tmp_path, capsys):
    out = tmp_path / "demo"
    main(["synth", "--people", "1", "--scenario", "travel", "--out", str(out)])
    page = tmp_path / "report.html"
    args = ["report", str(out / "daily.csv"), "--truth", str(out / "truth.json")]
    assert main([*args, "--window", "365", "--out", str(page)]) == 0
    assert "wrote" in capsys.readouterr().out
    text = page.read_text()
    assert "time zone: " in text and Metric.SLEEP_DURATION.label.capitalize() in text
    assert main([*args, "--window", "3", "--out", str(page)]) == 2
