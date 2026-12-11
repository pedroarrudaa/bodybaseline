from bodybaseline import rules as rules_module
from bodybaseline import safety
from bodybaseline.advice import ADVICE, ESCALATION, Advice, Dropped, Sentence
from bodybaseline.cli import main
from bodybaseline.daily import Metric
from bodybaseline.findings import analyse_person
from bodybaseline.report import _ticks, render
from bodybaseline.synth import Truth, generate_person

RULES = rules_module.load()


def person_data(person):
    metrics = {}
    for o in person.observations:
        metrics.setdefault(o.metric, {})[o.day] = o
    return metrics


def test_report_shows_findings_charts_and_tables():
    person = generate_person("p001", seed=7, scenarios=["illness_onset", "device_swap"])
    metrics = person_data(person)
    analysis = analyse_person("p001", metrics, RULES)
    truth = Truth(person.start, person.days, tuple(person.scenarios))
    page = render(analysis, metrics, RULES, truth)
    assert page.startswith("<!DOCTYPE html>")
    assert "Not a medical device." in page
    for number, finding in enumerate(analysis.findings, start=1):
        assert f"&#9650; F{number}" in page and finding.id in page
    assert page.count("<div class='chart'>") == 4
    assert page.count("Table view") == 4
    assert "new device: synthetic-watch-" in page
    assert "truth: illness onset" in page
    assert "http://" not in page and "https://" not in page  # works offline


def test_report_without_truth_or_findings():
    person = generate_person("p002", seed=7, scenarios=[], days=60)
    metrics = person_data(person)
    analysis = analyse_person("p002", metrics, RULES)
    analysis.findings = []
    page = render(analysis, metrics, RULES)
    assert "No lasting deviation" in page and "class='truth'" not in page


def test_untrusted_text_is_escaped():
    person = generate_person("p003", seed=7, scenarios=[], days=40)
    metrics = person_data(person)
    analysis = analyse_person("</script><b>x", metrics, RULES)
    page = render(analysis, metrics, RULES)
    assert "</script><b>x" not in page
    assert "&lt;/script&gt;&lt;b&gt;x" in page


def test_ticks_are_round():
    assert _ticks(52.3, 77.9) == [50, 55, 60, 65, 70, 75, 80]
    assert _ticks(5.5, 10.2) == [5, 6, 7, 8, 9, 10, 11]
    assert _ticks(1200, 14800) == [0, 2500, 5000, 7500, 10000, 12500, 15000]


def test_report_command(tmp_path, capsys):
    out = tmp_path / "demo"
    main(["synth", "--people", "1", "--scenario", "travel", "--out", str(out)])
    page = tmp_path / "report.html"
    args = [
        "report",
        str(out / "daily.csv"),
        "--truth",
        str(out / "truth.json"),
        "--out",
        str(page),
    ]
    assert main(args) == 0
    assert "wrote" in capsys.readouterr().out
    text = page.read_text()
    assert "time zone: " in text and Metric.SLEEP_DURATION.label.capitalize() in text


def test_report_shows_checked_advice_with_links_to_findings():
    person = generate_person("p001", seed=7, scenarios=["illness_onset"])
    metrics = person_data(person)
    analysis = analyse_person("p001", metrics, RULES)
    last = analysis.findings[-1]
    number = f"F{len(analysis.findings)}"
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
    page = render(analysis, metrics, RULES, advice=shown)
    assert "<h2>Advice</h2>" in page
    assert f"Rest for a few days.<a class='cite' href='#{number}'" in page
    assert f"<div class='card' id='{number}'>" in page
    assert "Written by claude-opus-5 from the findings only." in page
    assert "Removed by the checks (1)" in page and "numbers not in the cited findings" in page

    rules = safety.load()
    escalated = Advice("p001", last.end, ESCALATION, rules.escalation)
    page = render(analysis, metrics, RULES, advice=escalated)
    assert "Talk to a doctor" in page and "No model was asked." in page
    assert render(analysis, metrics, RULES).count("<h2>Advice</h2>") == 0
