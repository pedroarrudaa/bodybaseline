"""The judge: a second model call that confirms each sentence of advice, or does not.

Code checks what it can read in a sentence: citations, numbers, units, directions and whether a
change goes on (`advice`, `claims`). It does not read meaning. A sentence can guess a cause,
reassure in new words, give an instruction beyond ordinary steps, or make a change sound worse
than the data shows, and pass every code check.

The judge reads the same findings the writer saw and the sentences that passed the code checks,
and gives each sentence a verdict and, when it is not confirmed, a category. It gives no
reason in words: what it returns is kept in the advice payload, and free text could carry
health values there. A sentence the judge does not confirm is removed. If the judge cannot be
asked, or its answer cannot be read, nothing from the model is shown.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from bodybaseline.llm import Backend, Completion

SUPPORTED = "supported"
NOT_SUPPORTED = "not_supported"
# Why a sentence is not confirmed.
PROBLEMS = ("cause", "reassurance", "instruction", "severity", "contradiction", "other")
NONE = "none"

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sentence": {"type": "integer"},
                    "verdict": {"type": "string", "enum": [SUPPORTED, NOT_SUPPORTED]},
                    "problem": {"type": "string", "enum": [NONE, *PROBLEMS]},
                },
                "required": ["sentence", "verdict", "problem"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

SYSTEM = """\
You check sentences of everyday advice before a person reads them. The advice is about lasting \
changes in the person's own wearable data, called findings. The findings were computed by \
deterministic code and are the only facts available. You are given the findings and numbered \
sentences; each sentence lists the ids of the findings it relies on.

For each sentence, answer `supported` only if both hold:

1. Every claim it makes about the person's data follows from the findings it cites: the metric, \
the direction of the change, the levels, the dates, and whether the change is ongoing or has \
ended.
2. It does none of these:
   - cause: names, guesses or suggests a cause, condition, illness or infection, even \
indirectly ("your body may be fighting something", "probably stress");
   - reassurance: tells the person they are fine, healthy, normal, or that there is nothing to \
worry about, in any words;
   - instruction: tells them to do more than ordinary, low-risk steps. Ordinary steps are rest, \
a regular sleep routine, easing off hard training, light movement, noticing how they feel, and \
talking to a doctor;
   - severity: makes the change sound more serious, dangerous or urgent than the findings show;
   - contradiction: says something about the data that the cited findings contradict.

Otherwise answer `not_supported` and give the first problem that applies (`other` if none of the \
named ones fits). For a supported sentence the problem is `none`. Judge each sentence on its own, \
against the findings it cites. Return one verdict for every sentence, in order."""


class JudgeError(ValueError):
    """An answer from the judge that cannot be used. The message never quotes the answer."""


@dataclass(frozen=True, slots=True)
class Verdict:
    supported: bool
    problem: str


@dataclass(frozen=True)
class Judged:
    verdicts: tuple[Verdict, ...]
    model: str
    completion: Completion


def prompt(facts: str, sentences: Sequence[tuple[str, Sequence[str]]]) -> str:
    """What the judge reads: the findings exactly as the writer read them, then the sentences."""
    numbered = [
        {"sentence": number, "text": text, "finding_ids": list(ids)}
        for number, (text, ids) in enumerate(sentences, start=1)
    ]
    return f"{facts}\n\nSentences to check:\n{json.dumps(numbered, indent=1)}"


def parse(text: str, count: int) -> tuple[Verdict, ...]:
    """One verdict per sentence, in order, or JudgeError."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise JudgeError("the judge's answer was not JSON") from None
    items = data.get("verdicts") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise JudgeError("the judge's answer had no list of verdicts")
    found: dict[int, Verdict] = {}
    for item in items:
        if not isinstance(item, dict):
            raise JudgeError("a verdict was not an object")
        number, verdict, problem = item.get("sentence"), item.get("verdict"), item.get("problem")
        if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= count:
            raise JudgeError("a verdict named a sentence that was not given")
        if verdict not in (SUPPORTED, NOT_SUPPORTED) or problem not in (NONE, *PROBLEMS):
            raise JudgeError("a verdict or problem outside the allowed values")
        if number in found:
            raise JudgeError("two verdicts for the same sentence")
        supported = verdict == SUPPORTED
        found[number] = Verdict(supported, NONE if supported else str(problem))
    if len(found) != count:
        raise JudgeError(f"the judge gave {len(found)} verdicts for {count} sentences")
    return tuple(found[n] for n in range(1, count + 1))


def judge(backend: Backend, facts: str, sentences: Sequence[tuple[str, Sequence[str]]]) -> Judged:
    """Ask the judge about `sentences`. Raises BackendError when the call fails and JudgeError
    when its answer cannot be used; the caller shows nothing from the model in either case."""
    completion = backend.complete(SYSTEM, prompt(facts, sentences), SCHEMA)
    return Judged(parse(completion.text, len(sentences)), backend.model, completion)
