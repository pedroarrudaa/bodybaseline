"""`bodybaseline demo`: the whole pipeline on one synthetic person, with no network and no API key.

It writes the person's data, truth and consent (marked synthetic), finds the changes, decides
what to show on the last day of an illness scenario using an answer recorded once from a model,
and writes the report. Every file
lands in one folder, so each step can be run again by hand from there.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from bodybaseline import advice, consent, daily, report, safety, synth
from bodybaseline import rules as rules_module
from bodybaseline.findings import analyse_person
from bodybaseline.llm import ReplayBackend

PERSON = "p001"
SEED = 7
SCENARIOS = ("illness_onset", "device_swap")
RECORDING = "advice-demo.jsonl"


@dataclass(frozen=True)
class Demo:
    """What the demo wrote, and the decision it shows."""

    directory: Path
    data: Path
    truth: Path
    consent: Path
    recording: Path
    payload: Path
    report: Path
    values: int
    scenarios: tuple[synth.Scenario, ...]
    advice: advice.Advice


def run(directory: str | Path) -> Demo:
    directory = Path(directory)
    person = synth.generate_person(PERSON, SEED, scenarios=list(SCENARIOS))
    data, truth_path = synth.write_cohort([person], directory, SEED)
    recording = directory / RECORDING
    with resources.as_file(resources.files("bodybaseline") / "recordings" / RECORDING) as src:
        shutil.copyfile(src, recording)

    # Read the file back, as a product would: the recorded answer was made from this file.
    observations = daily.read(data)
    metrics = daily.group(observations)[PERSON]
    truth = synth.read_truth(truth_path)[PERSON]
    consent_path = directory / synth.CONSENT_FILE
    events = consent.read(consent_path)
    rules, safety_rules = rules_module.load(), safety.load()
    analysis = analyse_person(PERSON, metrics, rules)
    illness = next(s for s in truth.scenarios if s.kind == "illness_onset")
    backend = ReplayBackend(recording)
    shown = advice.advise(analysis, rules, safety_rules, backend, illness.end, events)

    payload = directory / "advice.json"
    payload.write_text(json.dumps(shown.as_dict(), indent=1, ensure_ascii=False) + "\n", "utf-8")
    page = directory / "report.html"
    page.write_text(report.render(analysis, metrics, rules, safety_rules, shown, truth), "utf-8")
    return Demo(
        directory,
        data,
        truth_path,
        consent_path,
        recording,
        payload,
        page,
        len(observations),
        truth.scenarios,
        shown,
    )
