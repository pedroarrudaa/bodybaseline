"""Shared pieces for fake models in the tests."""

import json

from bodybaseline import judge
from bodybaseline.llm import Completion


def judge_reply(system, prompt, problem=None):
    """What a judge answers, if this call is the judge's: every sentence confirmed, or with
    `problem`, every sentence refused for that problem. None for any other call."""
    if system != judge.SYSTEM:
        return None
    sentences = json.loads(prompt.split("Sentences to check:\n", 1)[1])
    verdict = {"verdict": "supported", "problem": "none"}
    if problem:
        verdict = {"verdict": "not_supported", "problem": problem}
    verdicts = [{"sentence": s["sentence"], **verdict} for s in sentences]
    return Completion(json.dumps({"verdicts": verdicts}), 500, 40, 0.5)
