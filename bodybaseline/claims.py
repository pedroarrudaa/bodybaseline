"""Claims: does a sentence say what its cited findings say?

The citation check in `advice` makes sure a sentence cites findings that exist and uses only
numbers found in them. A sentence can pass it and still be wrong: the right numbers under the
wrong metric, a rise told as a fall, the usual level and the measured one swapped, or a change
that has ended told as still going on. This module reads the sentence for those claims and
compares each one with the findings it cites.

It is code, not a model, so it only checks claims it can read: a number with a unit, a number
after "usual", a word of direction near a metric, and a few fixed phrases about whether a change
goes on. It does not judge what a sentence means beyond that (a guessed cause, a reassurance in
new words, an instruction); those are measured by `claims_eval` and left to a later check.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from bodybaseline.daily import Metric
from bodybaseline.findings import Finding

UP, DOWN = "up", "down"

# How people name each metric. Heart-rate variability comes before heart rate, so that
# "heart-rate variability" is never read as a heart rate.
MENTIONS: tuple[tuple[Metric, str], ...] = (
    (Metric.HRV_RMSSD, r"heart[- ]rate[- ]variability|\bhrv\b|\brmssd\b|\bvariability\b"),
    (Metric.RESTING_HEART_RATE, r"(?:resting )?heart[- ]rate|\bpulse\b|\brhr\b"),
    (Metric.SLEEP_DURATION, r"\bsleep(?:ing)?\b|\bslept\b|\basleep\b"),
    (Metric.STEPS, r"\bsteps?\b|\bstep count\b|\bwalk(?:ed|ing)?\b"),
)

# A unit after a number names the metric the number belongs to; "%" belongs to the metric
# being talked about.
UNITS: dict[str, Metric | None] = {
    "bpm": Metric.RESTING_HEART_RATE,
    "beats per minute": Metric.RESTING_HEART_RATE,
    "ms": Metric.HRV_RMSSD,
    "milliseconds": Metric.HRV_RMSSD,
    "h": Metric.SLEEP_DURATION,
    "hr": Metric.SLEEP_DURATION,
    "hrs": Metric.SLEEP_DURATION,
    "hour": Metric.SLEEP_DURATION,
    "hours": Metric.SLEEP_DURATION,
    "min": Metric.SLEEP_DURATION,
    "mins": Metric.SLEEP_DURATION,
    "minute": Metric.SLEEP_DURATION,
    "minutes": Metric.SLEEP_DURATION,
    "steps": Metric.STEPS,
    "step": Metric.STEPS,
    "%": None,
    "percent": None,
}
COUNTS = ("day", "days", "night", "nights", "week", "weeks", "time", "times")

# "fall" is left out: "fall asleep" says nothing about a change.
UP_WORDS = frozenset(
    ("above", "higher", "high", "elevated", "raised", "rose", "risen", "rising", "increased")
    + ("increase", "increasing", "up", "more", "climbed", "jumped", "rise", "jump", "climb")
)
DOWN_WORDS = frozenset(
    ("below", "lower", "low", "reduced", "dropped", "drop", "dropping", "fell", "fallen")
    + ("falling", "decreased", "decrease", "decreasing", "down", "less", "fewer", "dipped")
    + ("declined", "dip", "decline")
)
USUAL_WORDS = r"usual|normal|typical|baseline|range"
# A word of direction just before a metric: "a lower heart rate", "a drop in your steps".
LEADING = re.compile(
    rf"\b(?:{'|'.join(sorted(UP_WORDS | DOWN_WORDS))})\s+(?:in\s+)?(?:your\s+)?$", re.IGNORECASE
)
# The words just before a number that make it the usual level: "a usual 66", "your usual of 66".
USUAL_BEFORE = re.compile(
    r"\b(?:usual|normal|typical|baseline)(?:\s+(?:level|value|average|figure))?"
    r"(?:\s+(?:of|is|was|at|around|about|near))?$"
)

# Ways back to the usual level, which name a direction opposite to the change itself.
RETURNS = re.compile(
    r"\b(?:come|came|coming|comes|gone|went|go|going|settled|settling|eased|easing)\s+"
    r"(?:back\s+)?(?:down|up)\b|\bback\s+(?:down|up)\b",
    re.IGNORECASE,
)
# A conditional or a step to take describes no change in the data: "talk to a doctor if your
# heart rate rises", "until you feel steady". It is left out before directions are read.
CONDITIONAL = re.compile(r"\b(?:if|when|whenever|until|unless|in case)\b[^,;.]*", re.IGNORECASE)
CLAUSES = re.compile(r";|,\s|\s(?:while|whereas|but|so|although|though)\s|\s[–—]\s", re.IGNORECASE)

ONGOING = re.compile(
    r"\bstill\s+(?:going\s+on|ongoing|continuing|happening|present|running|there|lasting)\b"
    r"|\b(?:is|are|remains?|stays?)\s+ongoing\b|\bcontinues\b|\bcontinuing\b"
    r"|\b(?:has|have)\s+not\s+(?:yet\s+)?ended\b|\b(?:hasn't|haven't)\s+(?:yet\s+)?ended\b"
    r"|\bnot\s+(?:yet\s+)?over\b",
    re.IGNORECASE,
)
ENDED = re.compile(
    r"(?<!not )(?<!n't )\b(?:has|have)\s+(?:now\s+|since\s+|also\s+|both\s+)*"
    r"(?:ended|passed|stopped|finished|eased)\b"
    r"|(?<!not )\b(?:is|are)\s+(?:now\s+)?over\b|\bno\s+longer\b"
    r"|(?<!not )(?<!n't )\b(?:ended|passed)\b"
    r"|\bback\s+(?:to|within|in)\s+(?:your\s+)?(?:usual|normal|typical)\b",
    re.IGNORECASE,
)

NUMBER = re.compile(r"(?<![\w.,])(\d+(?:,\d{3})*(?:\.\d+)?)(?![\w,]*\d)")
# A sleep duration such as "7 h 25 min" is one value: its hours alone say little.
DURATION = r"\b(\d+)\s*(?:h|hr|hrs|hours?)\s+(\d{1,2})\s*(?:min|mins|minutes?)\b"
TOKEN = re.compile(
    r"(?P<date>\b\d{4}-\d{2}-\d{2}\b)"
    r"|(?P<duration>\b\d+\s*(?:h|hr|hrs|hours?)\s+\d{1,2}\s*(?:min|mins|minutes?)\b)"
    r"|(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>%|[a-z]+(?: per minute)?)?"
    r"|(?P<word>[a-z]+(?:[-'][a-z]+)*)",
    re.IGNORECASE,
)


def normal(number: str) -> str:
    """A number written the way `advice.numbers` writes it: no thousands commas, no trailing
    zeros."""
    text = number.replace(",", "")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.lstrip("0") or "0"


@dataclass
class Facts:
    """What the cited findings say about one metric."""

    metric: Metric
    directions: set[str] = field(default_factory=set)
    numbers: set[str] = field(default_factory=set)
    usual: set[str] = field(default_factory=set)


def _part_metric(part: str, finding: Finding) -> tuple[Metric, str] | None:
    if len(finding.metrics) == 1:
        return finding.metrics[0], part
    for metric in finding.metrics:
        if part.startswith(metric.label + " "):
            return metric, part[len(metric.label) + 1 :]
    return None


def facts(findings: Sequence[Finding]) -> dict[Metric, Facts]:
    """Each metric's direction, numbers and usual level, read from the findings' summaries: the
    same text the model was given, so a sentence is held to what it could see."""
    found: dict[Metric, Facts] = {}
    for finding in findings:
        _, _, body = finding.summary.partition(": ")
        for part in body.rstrip(".").split("; "):
            named = _part_metric(part, finding)
            if named is None:
                continue
            metric, text = named
            entry = found.setdefault(metric, Facts(metric))
            entry.numbers |= {normal(n) for n in NUMBER.findall(text)} | _durations(text)
            _, _, rest = text.partition(" on average against a usual ")
            usual, _, change = rest.partition(" (")
            entry.usual |= {normal(n) for n in NUMBER.findall(usual)} | _durations(usual)
            if re.search(r"\b(?:higher|more)\)?$", change):
                entry.directions.add(UP)
            elif re.search(r"\b(?:lower|less)\)?$", change):
                entry.directions.add(DOWN)
    return found


def _durations(text: str) -> set[str]:
    """Each sleep duration in a text, as minutes: "7 h 25 min" is "445 min"."""
    return {f"{int(h) * 60 + int(m)} min" for h, m in re.findall(DURATION, text, re.IGNORECASE)}


def _mentions(text: str) -> list[tuple[int, int, Metric]]:
    """Every metric named in a text, as (start, end, metric), without overlaps."""
    taken: list[tuple[int, int, Metric]] = []
    for metric, pattern in MENTIONS:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if not any(match.start() < end and start < match.end() for start, end, _ in taken):
                taken.append((match.start(), match.end(), metric))
    return sorted(taken)


def _unit_metric(unit: str | None) -> tuple[bool, Metric | None]:
    """(is a metric unit, the metric it names). A unit such as "days" is not a metric unit."""
    if unit is None:
        return False, None
    unit = unit.lower()
    if unit in UNITS:
        return True, UNITS[unit]
    return False, None


def _numbers(clause: str, current: Metric | None, known: dict[Metric, Facts]) -> list[str]:
    """Problems with the numbers of one clause. `current` is the metric last named before it."""
    problems = []
    mentions = _mentions(clause)
    words: list[str] = []
    for match in TOKEN.finditer(clause):
        if match.group("word"):
            words.append(match.group("word").lower())
            continue
        if match.group("duration"):
            (number,) = _durations(match.group("duration"))
            unit = "min"
        elif match.group("date") or not match.group("number"):
            continue
        else:
            number, unit = normal(match.group("number")), match.group("unit")
        before = words[-4:]
        words.append("#")  # a number ends what "usual" can refer to
        if unit and unit.lower() in COUNTS:
            continue
        named = [m for start, _, m in mentions if start < match.start()]
        metric = named[-1] if named else current
        is_unit, by_unit = _unit_metric(unit)
        if not is_unit and unit:
            words.append(unit.lower())
        shown = match.group("duration") or (
            f"{match.group('number')}{' ' + unit if is_unit and unit else ''}"
        )
        if by_unit is not None:
            if named and named[-1] is not by_unit:
                problems.append(f"{shown} is a {by_unit.label} unit, said of {named[-1].label}")
                continue
            metric = by_unit
        usual_role = bool(USUAL_BEFORE.search(" ".join(before)))
        if metric is None or not (is_unit or usual_role):
            continue
        if metric not in known:
            problems.append(f"{shown} is given for {metric.label}, which no cited finding covers")
        elif number not in known[metric].numbers:
            problems.append(f"{shown} is not a {metric.label} number in the cited findings")
        elif usual_role and number not in known[metric].usual:
            problems.append(f"{shown} is called the usual {metric.label}, which it is not")
    return problems


def _directions(clause: str, current: Metric | None, known: dict[Metric, Facts]) -> list[str]:
    """Problems with the directions told in one clause."""
    text = RETURNS.sub(" ", clause)
    mentions = _mentions(text)
    spans = [(start, metric) for start, _, metric in mentions] or [(0, current)]
    if mentions and mentions[0][0] > 0:
        spans.insert(0, (0, current))
    problems = []
    for index, (start, metric) in enumerate(spans):
        end = spans[index + 1][0] if index + 1 < len(spans) else len(text)
        segment = text[start:end]
        before = text[max(0, start - 40) : start]
        told = _told(segment, before)
        if metric is None or not told:
            continue
        # A direction counts only beside a number or the usual level: "build your walking back
        # up" is a suggestion, "your walking was down on your usual" is a claim.
        anchored = re.search(rf"\d|\b(?:{USUAL_WORDS})\b", segment, re.IGNORECASE)
        lead = LEADING.search(before)
        if not (anchored or lead):
            continue
        if metric not in known:
            problems.append(f"says {metric.label} changed, which no cited finding covers")
            continue
        wrong = told - known[metric].directions
        if wrong and not (told & known[metric].directions):
            actual = "rose" if UP in known[metric].directions else "fell"
            problems.append(f"says {metric.label} went {wrong.pop()}; it {actual}")
    return problems


def _told(segment: str, before: str) -> set[str]:
    """The directions a segment tells about its metric, including a word just before the metric
    such as "a lower heart rate" or "a drop in your steps"."""
    told = set()
    lead = re.search(r"\b([a-z]+)\s+(?:in\s+)?(?:your\s+)?$", before, re.IGNORECASE)
    words = [w.lower() for w in re.findall(r"[a-z]+(?:-[a-z]+)*", segment, re.IGNORECASE)]
    if lead:
        words.insert(0, lead.group(1).lower())
    for word in words:
        if word in UP_WORDS:
            told.add(UP)
        elif word in DOWN_WORDS:
            told.add(DOWN)
    return told


def _status(text: str, ids: Collection[str], ongoing: Collection[str]) -> list[str]:
    says_ongoing, says_ended = bool(ONGOING.search(text)), bool(ENDED.search(text))
    cited_ongoing = any(i in ongoing for i in ids)
    cited_ended = any(i not in ongoing for i in ids)
    if says_ongoing and not says_ended and not cited_ongoing:
        return ["says the change goes on; every cited finding has ended"]
    if says_ended and not says_ongoing and not cited_ended:
        return ["says the change has ended; every cited finding is ongoing"]
    return []


def problems(
    text: str, cited: Sequence[Finding], ongoing: Collection[str] | None = None
) -> list[str]:
    """Every claim in a sentence that its cited findings contradict; empty when none does.

    `ongoing` holds the ids of the findings still going on. With None, what the sentence says
    about a change going on or having ended is not checked.
    """
    known = facts(cited)
    found: list[str] = []
    current: Metric | None = None
    stated = CONDITIONAL.sub(" ", text)
    for clause in CLAUSES.split(text):
        found += _numbers(clause, current, known)
        mentions = _mentions(clause)
        if mentions:
            current = mentions[-1][2]
    current = None
    for clause in CLAUSES.split(stated):
        found += _directions(clause, current, known)
        mentions = _mentions(clause)
        if mentions:
            current = mentions[-1][2]
    if ongoing is not None:
        found += _status(stated, [f.id for f in cited], ongoing)
    return list(dict.fromkeys(found))
