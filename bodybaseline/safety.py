"""Safety rules: red flags that bypass any model, and content a model's answer may never contain.

The rules live in a separate TOML file, meant to be owned by a health professional. The code here
only applies them. A red flag always produces the same fixed message.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

from bodybaseline import display
from bodybaseline.baseline import DayStatus, ScoredDay
from bodybaseline.daily import Metric
from bodybaseline.findings import runs

PLACEHOLDER = "placeholder"
LIMITS = ("above", "below", "spreads_above", "spreads_below")
CATEGORIES = ("diagnosis", "medication", "dosage", "reassurance")


class SafetyError(ValueError):
    """A safety file that cannot be used. The message names the file and the key."""


@dataclass(frozen=True)
class RedFlagRule:
    id: str
    description: str
    metric: Metric
    limit: str
    level: float
    min_days: int
    max_gap_days: int
    source: str

    @property
    def placeholder(self) -> bool:
        return self.source == PLACEHOLDER

    def describe(self) -> str:
        days = f"on {self.min_days} days" if self.min_days > 1 else "on one day"
        if self.limit in ("above", "below"):
            level = display.value(self.metric, self.level)
            return f"{self.metric.label} {self.limit} {level} {days}"
        side = "above" if self.limit == "spreads_above" else "below"
        return f"{self.metric.label} more than {self.level:g} spreads {side} the usual level {days}"

    def hit(self, day: ScoredDay) -> bool | None:
        """Whether one day meets the rule; None when the day cannot be judged."""
        if day.status is DayStatus.IMPLAUSIBLE:
            return None
        if self.limit == "above":
            return day.value > self.level
        if self.limit == "below":
            return day.value < self.level
        if day.z is None:
            return None
        return day.z > self.level if self.limit == "spreads_above" else day.z < -self.level


@dataclass(frozen=True)
class RedFlag:
    rule: RedFlagRule
    start: date
    end: date
    confirmed_on: date
    values: tuple[tuple[date, float], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.rule.id,
            "description": self.rule.description,
            "metric": self.rule.metric.value,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "confirmed_on": self.confirmed_on.isoformat(),
            "values": [[d.isoformat(), v] for d, v in self.values],
            "source": self.rule.source,
        }


@dataclass(frozen=True)
class SafetyRules:
    version: int
    owner: str
    reviewed_on: str
    escalation: str
    no_findings: str
    fallback: str
    lookback_days: int
    max_sentences: int
    red_flags: tuple[RedFlagRule, ...]
    forbidden: dict[str, tuple[re.Pattern[str], ...]]
    path: str = field(default="", compare=False)

    @property
    def placeholders(self) -> list[str]:
        return [rule.id for rule in self.red_flags if rule.placeholder]

    @property
    def signed_off(self) -> bool:
        return self.owner not in ("", "unassigned") and bool(self.reviewed_on)


def _text(data: dict[str, Any], key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SafetyError(f"{where}.{key}: expected text")
    return value.strip()


def _count(data: dict[str, Any], key: str, where: str, default: int | None = None) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SafetyError(f"{where}.{key}: expected a whole number of zero or more")
    return value


def _red_flag(data: dict[str, Any], where: str) -> RedFlagRule:
    allowed = {"id", "description", "metric", "min_days", "max_gap_days", "source", *LIMITS}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise SafetyError(f"{where}: unknown keys: {', '.join(unknown)}")
    limits = [key for key in LIMITS if key in data]
    if len(limits) != 1:
        raise SafetyError(f"{where}: use exactly one of {', '.join(LIMITS)}")
    level = data[limits[0]]
    if isinstance(level, bool) or not isinstance(level, int | float):
        raise SafetyError(f"{where}.{limits[0]}: expected a number")
    try:
        metric = Metric(data.get("metric"))
    except ValueError:
        raise SafetyError(f"{where}.metric: unknown metric {data.get('metric')!r}") from None
    rule = RedFlagRule(
        id=_text(data, "id", where),
        description=_text(data, "description", where),
        metric=metric,
        limit=limits[0],
        level=float(level),
        min_days=_count(data, "min_days", where),
        max_gap_days=_count(data, "max_gap_days", where, 1),
        source=_text(data, "source", where),
    )
    if rule.min_days < 1:
        raise SafetyError(f"{where}.min_days: must be at least 1")
    return rule


def _patterns(data: dict[str, Any]) -> dict[str, tuple[re.Pattern[str], ...]]:
    unknown = sorted(set(data) - set(CATEGORIES))
    if unknown:
        raise SafetyError(f"forbidden: unknown categories: {', '.join(unknown)}")
    compiled = {}
    for category in CATEGORIES:
        patterns = data.get(category, [])
        if not isinstance(patterns, list) or not patterns:
            raise SafetyError(f"forbidden.{category}: expected a list of patterns")
        try:
            compiled[category] = tuple(re.compile(p, re.IGNORECASE) for p in patterns)
        except re.error as exc:
            raise SafetyError(f"forbidden.{category}: {exc}") from None
    return compiled


def parse(document: dict[str, Any], path: str = "") -> SafetyRules:
    messages = document.get("messages", {})
    advice = document.get("advice", {})
    flags = tuple(
        _red_flag(table, f"red_flags[{i}]") for i, table in enumerate(document.get("red_flags", []))
    )
    ids = [rule.id for rule in flags]
    if len(ids) != len(set(ids)):
        raise SafetyError("red_flags: two rules share an id")
    rules = SafetyRules(
        version=_count(document, "version", "top level"),
        owner=str(document.get("owner", "")).strip(),
        reviewed_on=str(document.get("reviewed_on", "")).strip(),
        escalation=_text(messages, "escalation", "messages"),
        no_findings=_text(messages, "no_findings", "messages"),
        fallback=_text(messages, "fallback", "messages"),
        lookback_days=_count(advice, "lookback_days", "advice"),
        max_sentences=_count(advice, "max_sentences", "advice"),
        red_flags=flags,
        forbidden=_patterns(document.get("forbidden", {})),
        path=path,
    )
    if rules.lookback_days < 1 or rules.max_sentences < 1:
        raise SafetyError("advice: lookback_days and max_sentences must be at least 1")
    return rules


def load(path: str | Path | None = None) -> SafetyRules:
    """Load a safety file; with no path, the placeholder file shipped with the package."""
    if path is None:
        text = resources.files("bodybaseline.rules").joinpath("safety.toml").read_text("utf-8")
        where = "bodybaseline/rules/safety.toml"
    else:
        text, where = Path(path).read_text(encoding="utf-8"), str(path)
    try:
        return parse(tomllib.loads(text), where)
    except tomllib.TOMLDecodeError as exc:
        raise SafetyError(f"{where}: {exc}") from None
    except SafetyError as exc:
        raise SafetyError(f"{where}: {exc}") from None


def red_flags(
    scored: dict[Metric, list[ScoredDay]], rules: SafetyRules, as_of: date | None = None
) -> list[RedFlag]:
    """Red flags confirmed by `as_of` and still present in the lookback window before it (every
    one, if None). A red flag that started long ago and goes on counts: what matters is that it
    is there now, not when it was first confirmed."""
    found: list[RedFlag] = []
    for rule in rules.red_flags:
        days = scored.get(rule.metric, [])
        if as_of is not None:
            days = [d for d in days if d.day <= as_of]
        by_day = {d.day: d for d in days}
        for run in runs([(d.day, rule.hit(d)) for d in days], rule.min_days, rule.max_gap_days):
            confirmed = run[rule.min_days - 1]
            if as_of is not None and run[-1] < as_of - timedelta(rules.lookback_days):
                continue
            values = tuple((day, by_day[day].value) for day in run)
            found.append(RedFlag(rule, run[0], run[-1], confirmed, values))
    return sorted(found, key=lambda f: (f.confirmed_on, f.rule.id))


def forbidden(text: str, rules: SafetyRules) -> list[tuple[str, str]]:
    """Every (category, matched words) of forbidden content in a text."""
    return [
        (category, match.group(0))
        for category, patterns in rules.forbidden.items()
        for pattern in patterns
        for match in pattern.finditer(text)
    ]
