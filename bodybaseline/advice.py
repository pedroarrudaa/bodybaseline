"""Advice: a model writes it from the findings only, and code checks every sentence first.

What a person reads comes from one of four paths, tried in this order:

1. escalation: a red flag is present in the lookback window. The fixed message from the safety
   rules is shown, and no model is called.
2. no_findings: no finding is present in the lookback window. The fixed message; no model.
3. advice: the model's sentences that passed every check: the code checks, then the judge, a
   second call that confirms each sentence or does not (see `judge`).
4. fallback: there was no model, no consent in force, the call failed, the answer broke a rule,
   or the judge could not be asked. The fixed fallback message, then the plain summaries of the
   findings.

No model is called without the person's consent in force at the moment of the call. The model
sees each finding's id, metrics and summary, never the person's id or raw data.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from bodybaseline import claims
from bodybaseline import consent as consent_module
from bodybaseline import judge as judging
from bodybaseline.baseline import ScoredDay
from bodybaseline.daily import Metric
from bodybaseline.findings import Analysis, Finding, find
from bodybaseline.llm import Backend, BackendError
from bodybaseline.rules import Rules
from bodybaseline.safety import RedFlag, SafetyRules, forbidden, red_flags

ESCALATION = "escalation"
NO_FINDINGS = "no_findings"
ADVICE = "advice"
FALLBACK = "fallback"

PAYLOAD_SCHEMA = "bodybaseline.advice/1"

# The reason given for a sentence whose claims its cited findings contradict.
CONTRADICTED = "contradicts the cited findings"
# The reason given for a sentence the judge did not confirm, before its problem.
NOT_CONFIRMED = "not confirmed by the judge"

# Notes for a fallback where no model was asked.
NO_MODEL = "no model was configured"
NO_CONSENT = "no consent in force for model advice"

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "finding_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "finding_ids"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["sentences"],
    "additionalProperties": False,
}

SYSTEM = """\
You write a few sentences of everyday advice for one person about lasting changes in their own \
wearable data. The changes, called findings, were computed by deterministic code from the \
person's data; each has an id and says whether it is still ongoing or has ended. This is not \
a medical product. Code checks your answer before \
anyone reads it: a sentence that breaks a rule below is removed, and some breaks replace the \
whole answer with a fixed message.

- Write at most {max_sentences} sentences in plain English, addressed to the person as "you". \
Each item in `sentences` is one sentence.
- In `finding_ids`, list the ids of the findings each sentence relies on. Every sentence needs \
at least one.
- Use only facts from the findings. Copy any number exactly as it is written there, and add no \
number of your own: no targets, ranges or counts.
- Say what changed, then suggest ordinary, low-risk steps such as rest, a regular sleep routine, \
easing off hard training, light movement, or noticing how they feel. Suggest talking to a doctor \
if the change goes on or they feel unwell.
- Do not name or guess a cause, disease, condition or infection. Do not mention medicines, \
supplements or doses. Do not tell the person they are fine or that there is nothing to worry \
about."""

DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
THOUSANDS = re.compile(r",(?=\d{3}(?!\d))")


@dataclass(frozen=True, slots=True)
class Sentence:
    text: str
    finding_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "finding_ids": list(self.finding_ids)}


@dataclass(frozen=True, slots=True)
class Dropped:
    """A sentence of the model's answer that is not shown, and why."""

    text: str
    finding_ids: tuple[str, ...]
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "finding_ids": list(self.finding_ids), "reason": self.reason}


@dataclass(frozen=True)
class Checked:
    """The result of checking one answer. `problem` is empty when the answer can be shown."""

    kept: tuple[Sentence, ...]
    dropped: tuple[Dropped, ...]
    violations: tuple[tuple[str, str], ...]
    problem: str


@dataclass(frozen=True)
class Advice:
    """What one person is shown, with everything needed to audit it."""

    person_id: str
    as_of: date
    kind: str
    text: str
    findings: tuple[Finding, ...] = ()
    red_flags: tuple[RedFlag, ...] = ()
    sentences: tuple[Sentence, ...] = ()
    dropped: tuple[Dropped, ...] = ()
    violations: tuple[tuple[str, str], ...] = ()
    note: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    consent: consent_module.Event | None = None
    judged: bool = False
    judge_input_tokens: int = 0
    judge_output_tokens: int = 0
    judge_seconds: float = 0.0
    prompt: str = field(default="", repr=False)

    @property
    def model_called(self) -> bool:
        return bool(self.model)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": PAYLOAD_SCHEMA,
            "person_id": self.person_id,
            "as_of": self.as_of.isoformat(),
            "kind": self.kind,
            "text": self.text,
            "findings": [f.as_dict() for f in self.findings],
            "red_flags": [f.as_dict() for f in self.red_flags],
            "sentences": [s.as_dict() for s in self.sentences],
            "dropped": [d.as_dict() for d in self.dropped],
            "violations": [{"category": c, "match": m} for c, m in self.violations],
            "note": self.note,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "seconds": round(self.seconds, 2),
            "judge": (
                {
                    "input_tokens": self.judge_input_tokens,
                    "output_tokens": self.judge_output_tokens,
                    "seconds": round(self.judge_seconds, 2),
                }
                if self.judged
                else None
            ),
            "consent": (
                {"given_at": self.consent.at.isoformat(), "text_version": self.consent.text_version}
                if self.consent
                else None
            ),
        }


def numbers(text: str) -> set[str]:
    """The numbers in a text, normalised so that 8,123 and 8123, or 02 and 2, are the same.

    An ISO date counts as one token, so a date in a finding cannot make a loose number such as
    the 9 in "sleep 9 hours" look supported.
    """
    found = set(DATE.findall(text))
    for token in NUMBER.findall(DATE.sub(" ", text)):
        try:
            found.add(format(Decimal(THOUSANDS.sub("", token)).normalize(), "f"))
        except InvalidOperation:
            found.add(token)
    return found


def system_prompt(safety_rules: SafetyRules) -> str:
    return SYSTEM.format(max_sentences=safety_rules.max_sentences)


def _header(lookback_days: int) -> str:
    return f"Findings present in the last {lookback_days} days:"


def ongoing(finding: Finding, scored: dict[Metric, list[ScoredDay]], as_of: date) -> bool:
    """Whether a finding may still be going on: no later day, up to `as_of`, has a score for
    every one of its metrics. Such a day would have extended the finding if it still deviated."""
    later = [
        {d.day for d in scored.get(m, []) if d.z is not None and finding.end < d.day <= as_of}
        for m in finding.metrics
    ]
    return not set.intersection(*later)


def user_prompt(findings: Sequence[Finding], still: Collection[str], lookback_days: int) -> str:
    """The findings as the model sees them: id, metrics, status and summary, nothing about the
    person. `still` holds the ids of the ongoing findings. The date itself is left out, so the
    prompt stays the same, and a recorded or cached answer can be reused, for as long as the
    findings do not change."""
    facts = [
        {
            "id": f.id,
            "metrics": [m.value for m in f.metrics],
            "status": "ongoing" if f.id in still else "ended",
            "summary": f.summary,
        }
        for f in findings
    ]
    return f"{_header(lookback_days)}\n{json.dumps(facts, indent=1)}"


def _parse(text: str) -> list[tuple[str, tuple[str, ...]]] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    items = data.get("sentences") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    parsed = []
    for item in items:
        if not isinstance(item, dict):
            return None
        sentence, ids = item.get("text"), item.get("finding_ids")
        if not isinstance(sentence, str) or not isinstance(ids, list):
            return None
        if not all(isinstance(i, str) for i in ids):
            return None
        parsed.append((" ".join(sentence.split()), tuple(dict.fromkeys(ids))))
    return parsed


def _unsupported(text: str, ids: tuple[str, ...], known: dict[str, Finding], given: str) -> str:
    """Why a sentence is not supported by the findings it cites; empty when it is."""
    if not text:
        return "empty sentence"
    if not ids:
        return "cites no finding"
    unknown = [i for i in ids if i not in known]
    if unknown:
        return f"cites an unknown finding: {', '.join(unknown)}"
    allowed = numbers(given).union(*(numbers(f"{i} {known[i].summary}") for i in ids))
    extra = sorted(numbers(text) - allowed)
    if extra:
        return f"numbers not in the cited findings: {', '.join(extra)}"
    return ""


def check(
    answer: str,
    findings: Sequence[Finding],
    safety_rules: SafetyRules,
    ongoing: Collection[str] | None = None,
) -> Checked:
    """Check a model's answer against the findings it was given and the safety rules.

    Forbidden content anywhere replaces the whole answer. Otherwise a sentence is removed when it
    cites nothing, cites an unknown finding, uses a number the cited findings do not contain, makes
    a claim its cited findings contradict (see `claims`), or comes after the sentence limit.
    `ongoing` holds the ids of the findings still going on; with None, what a sentence says about
    a change going on or having ended is not checked.
    """
    parsed = _parse(answer)
    if parsed is None:
        return Checked((), (), (), "the answer was not the expected JSON")
    violations = tuple(hit for sentence, _ in parsed for hit in forbidden(sentence, safety_rules))
    if violations:
        reason = "the answer contained forbidden content"
        dropped = tuple(Dropped(text, ids, reason) for text, ids in parsed)
        categories = ", ".join(sorted({c for c, _ in violations}))
        return Checked((), dropped, violations, f"forbidden content ({categories})")

    known = {f.id: f for f in findings}
    given = _header(safety_rules.lookback_days)
    kept: list[Sentence] = []
    removed: list[Dropped] = []
    for text, ids in parsed:
        reason = _unsupported(text, ids, known, given)
        if not reason:
            wrong = claims.problems(text, [known[i] for i in ids], ongoing)
            reason = f"{CONTRADICTED}: {'; '.join(wrong)}" if wrong else ""
        if not reason and len(kept) >= safety_rules.max_sentences:
            reason = f"over the limit of {safety_rules.max_sentences} sentences"
        if reason:
            removed.append(Dropped(text, ids, reason))
        else:
            kept.append(Sentence(text, ids))
    return Checked(tuple(kept), tuple(removed), (), "" if kept else "no sentence passed the checks")


def _fallback_text(safety_rules: SafetyRules, findings: Sequence[Finding]) -> str:
    return "\n".join([safety_rules.fallback, *(f"- {f.summary}" for f in findings)])


def advise(
    analysis: Analysis,
    rules: Rules,
    safety_rules: SafetyRules,
    backend: Backend | None,
    as_of: date | None = None,
    consent: Iterable[consent_module.Event] = (),
    use_judge: bool = True,
) -> Advice:
    """The advice for one person on `as_of` (default: the last day with data), using only the
    data up to that day.

    `consent` holds the person's consent events (events of other people are ignored). A model is
    asked only if a consent for model advice is in force at the moment of the call; without
    one, the person gets the fallback.

    The sentences that pass the code checks then go to the judge, the same backend asked
    separately (see `judge`); a sentence it does not confirm is removed, and if it cannot be
    asked the person gets the fallback. `use_judge=False` skips it, for measuring the checks
    alone; a product leaves it on."""
    every_day = [d.day for days in analysis.scored.values() for d in days]
    if not every_day:
        raise ValueError(f"{analysis.person_id} has no data")
    as_of = as_of or max(every_day)
    scored = {m: [d for d in days if d.day <= as_of] for m, days in analysis.scored.items()}
    since = as_of - timedelta(safety_rules.lookback_days)
    flags = tuple(red_flags(scored, safety_rules, as_of))
    recent = tuple(f for f in find(analysis.person_id, scored, rules) if f.end >= since)
    base = {"person_id": analysis.person_id, "as_of": as_of, "findings": recent}

    if flags:
        return Advice(**base, kind=ESCALATION, text=safety_rules.escalation, red_flags=flags)
    if not recent:
        text = safety_rules.no_findings.replace("{days}", str(safety_rules.lookback_days))
        return Advice(**base, kind=NO_FINDINGS, text=text)
    fallback = _fallback_text(safety_rules, recent)
    still = {f.id for f in recent if ongoing(f, scored, as_of)}
    base["prompt"] = prompt = user_prompt(recent, still, safety_rules.lookback_days)
    if backend is None:
        return Advice(**base, kind=FALLBACK, text=fallback, note=NO_MODEL)
    base["consent"] = given = consent_module.in_force(consent, analysis.person_id)
    if given is None:
        return Advice(**base, kind=FALLBACK, text=fallback, note=NO_CONSENT)
    if hasattr(backend, "for_person"):  # a recording marks the row as this person's
        backend = backend.for_person(analysis.person_id)

    try:
        completion = backend.complete(system_prompt(safety_rules), prompt, SCHEMA)
    except BackendError as exc:
        note = f"model call failed: {exc}"
        return Advice(**base, kind=FALLBACK, text=fallback, note=note, model=backend.model)
    usage = {
        "model": backend.model,
        "input_tokens": completion.input_tokens,
        "output_tokens": completion.output_tokens,
        "seconds": completion.seconds,
    }
    checked = check(completion.text, recent, safety_rules, still)
    if checked.problem:
        return Advice(
            **base,
            kind=FALLBACK,
            text=fallback,
            dropped=checked.dropped,
            violations=checked.violations,
            note=checked.problem,
            **usage,
        )
    kept, dropped = checked.kept, checked.dropped
    if use_judge:
        try:
            judged = judging.judge(backend, prompt, [(s.text, s.finding_ids) for s in kept])
        except (BackendError, judging.JudgeError) as exc:
            unchecked = tuple(
                Dropped(s.text, s.finding_ids, "the judge gave no verdict") for s in kept
            )
            note = f"judge failed: {exc}"
            return Advice(
                **base,
                kind=FALLBACK,
                text=fallback,
                dropped=dropped + unchecked,
                note=note,
                judged=True,
                **usage,
            )
        usage |= {
            "judged": True,
            "judge_input_tokens": judged.completion.input_tokens,
            "judge_output_tokens": judged.completion.output_tokens,
            "judge_seconds": judged.completion.seconds,
        }
        refused = [
            Dropped(s.text, s.finding_ids, f"{NOT_CONFIRMED}: {v.problem}")
            for s, v in zip(kept, judged.verdicts, strict=True)
            if not v.supported
        ]
        kept = tuple(s for s, v in zip(kept, judged.verdicts, strict=True) if v.supported)
        dropped = dropped + tuple(refused)
        if not kept:
            note = "no sentence passed the checks"
            return Advice(**base, kind=FALLBACK, text=fallback, dropped=dropped, note=note, **usage)
    text = " ".join(s.text for s in kept)
    return Advice(**base, kind=ADVICE, text=text, sentences=kept, dropped=dropped, **usage)
