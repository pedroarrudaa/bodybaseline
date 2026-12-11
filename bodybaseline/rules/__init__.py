"""Detection rules, read from a TOML file so that no threshold is hidden in code."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path
from typing import Any

from bodybaseline.daily import Metric

SCALES = ("linear", "log")
CONCERNS = ("high", "low")


class RulesError(ValueError):
    """A rules file that cannot be used. The message names the file and the key."""


@dataclass(frozen=True)
class BaselineRules:
    window_days: int = 28
    min_history_days: int = 14
    travel_washout_days: int = 3
    device_reset: bool = True


@dataclass(frozen=True)
class MetricRules:
    scale: str
    spread_floor: float
    concern: str = "high"
    threshold: float = 2.0
    min_days: int = 3
    max_gap_days: int = 1
    average_days: int = 1


@dataclass(frozen=True)
class PatternRules:
    kind: str
    description: str
    metrics: tuple[Metric, ...]
    threshold: float
    min_days: int
    max_gap_days: int = 1


@dataclass(frozen=True)
class Rules:
    version: int
    baseline: BaselineRules
    metrics: dict[Metric, MetricRules]
    patterns: tuple[PatternRules, ...] = ()
    path: str = field(default="", compare=False)


def _table(data: Any, where: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RulesError(f"{where}: expected a table")
    return data


def _only(data: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise RulesError(f"{where}: unknown keys: {', '.join(unknown)}")


def _number(data: dict[str, Any], key: str, where: str, default: Any = None) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise RulesError(f"{where}.{key}: expected a number of zero or more, got {value!r}")
    return float(value)


def _whole(data: dict[str, Any], key: str, where: str, default: Any = None) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RulesError(f"{where}.{key}: expected a whole number of zero or more, got {value!r}")
    return value


def _choice(data: dict[str, Any], key: str, options: tuple[str, ...], where: str, default=None):
    value = data.get(key, default)
    if value not in options:
        raise RulesError(f"{where}.{key}: expected one of {', '.join(options)}, got {value!r}")
    return value


def _baseline(data: dict[str, Any], where: str) -> BaselineRules:
    _only(data, {f.name for f in fields(BaselineRules)}, where)
    defaults = BaselineRules()
    reset = data.get("device_reset", defaults.device_reset)
    if not isinstance(reset, bool):
        raise RulesError(f"{where}.device_reset: expected true or false")
    rules = BaselineRules(
        window_days=_whole(data, "window_days", where, defaults.window_days),
        min_history_days=_whole(data, "min_history_days", where, defaults.min_history_days),
        travel_washout_days=_whole(
            data, "travel_washout_days", where, defaults.travel_washout_days
        ),
        device_reset=reset,
    )
    if not 0 < rules.min_history_days <= rules.window_days:
        raise RulesError(f"{where}: min_history_days must be between 1 and window_days")
    return rules


def _metric(data: dict[str, Any], where: str) -> MetricRules:
    _only(data, {f.name for f in fields(MetricRules)}, where)
    defaults = MetricRules(scale="linear", spread_floor=0.0)
    rules = MetricRules(
        scale=_choice(data, "scale", SCALES, where),
        spread_floor=_number(data, "spread_floor", where),
        concern=_choice(data, "concern", CONCERNS, where, defaults.concern),
        threshold=_number(data, "threshold", where, defaults.threshold),
        min_days=_whole(data, "min_days", where, defaults.min_days),
        max_gap_days=_whole(data, "max_gap_days", where, defaults.max_gap_days),
        average_days=_whole(data, "average_days", where, defaults.average_days),
    )
    if rules.spread_floor <= 0 or rules.min_days < 1 or rules.average_days < 1:
        raise RulesError(
            f"{where}: spread_floor must be above 0, min_days and average_days at least 1"
        )
    return rules


def _pattern(data: dict[str, Any], where: str) -> PatternRules:
    _only(data, {f.name for f in fields(PatternRules)}, where)
    names = data.get("metrics")
    if not isinstance(names, list) or len(names) < 2:
        raise RulesError(f"{where}.metrics: a pattern needs a list of two or more metrics")
    try:
        metrics = tuple(Metric(name) for name in names)
    except ValueError as exc:
        raise RulesError(f"{where}.metrics: {exc}") from None
    kind, description = data.get("kind"), data.get("description")
    if not isinstance(kind, str) or not kind.isidentifier():
        raise RulesError(f"{where}.kind: expected a name such as recovery_strain")
    if not isinstance(description, str) or not description:
        raise RulesError(f"{where}.description: expected a sentence")
    rules = PatternRules(
        kind=kind,
        description=description,
        metrics=metrics,
        threshold=_number(data, "threshold", where),
        min_days=_whole(data, "min_days", where),
        max_gap_days=_whole(data, "max_gap_days", where, 1),
    )
    if rules.min_days < 1:
        raise RulesError(f"{where}.min_days: must be at least 1")
    return rules


def parse(document: dict[str, Any], path: str = "") -> Rules:
    """Build Rules from a parsed TOML document. Error messages name the key."""
    _only(document, {"version", "baseline", "metrics", "patterns"}, "top level")
    version = _whole(document, "version", "top level")
    baseline = _baseline(_table(document.get("baseline", {}), "baseline"), "baseline")
    tables = _table(document.get("metrics"), "metrics")
    missing = [m.value for m in Metric if m.value not in tables]
    if missing:
        raise RulesError(f"metrics: missing {', '.join(missing)}")
    metrics = {}
    for name, table in tables.items():
        try:
            metric = Metric(name)
        except ValueError:
            raise RulesError(f"metrics.{name}: unknown metric") from None
        metrics[metric] = _metric(_table(table, f"metrics.{name}"), f"metrics.{name}")
    patterns = tuple(
        _pattern(_table(table, f"patterns[{i}]"), f"patterns[{i}]")
        for i, table in enumerate(document.get("patterns", []))
    )
    kinds = [p.kind for p in patterns]
    if len(kinds) != len(set(kinds)):
        raise RulesError("patterns: two patterns share a kind")
    return Rules(version, baseline, metrics, patterns, path)


def load(path: str | Path | None = None) -> Rules:
    """Load a rules file; with no path, the default rules shipped with the package."""
    if path is None:
        text = resources.files("bodybaseline.rules").joinpath("default.toml").read_text("utf-8")
        where = "bodybaseline/rules/default.toml"
    else:
        text, where = Path(path).read_text(encoding="utf-8"), str(path)
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise RulesError(f"{where}: {exc}") from None
    try:
        return parse(document, where)
    except RulesError as exc:
        raise RulesError(f"{where}: {exc}") from None
