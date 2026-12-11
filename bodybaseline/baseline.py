"""Personal baselines: each metric's usual level and spread, from the person's own recent days.

For every day, the baseline is the median and the median absolute deviation of the valid days in
the window before it, never including the day itself. A day is scored in robust units: how many
spreads it sits away from the usual level. One odd day barely moves a median, which is why the
median is used instead of the mean.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from bodybaseline.daily import Metric, Observation, Series
from bodybaseline.rules import Rules

# Scales a median absolute deviation to a standard deviation when the noise is normal.
MAD_TO_SD = 1.4826


class DayStatus(StrEnum):
    SCORED = "scored"
    WARMING_UP = "warming_up"
    IMPLAUSIBLE = "implausible"
    TIME_ZONE_CHANGE = "time_zone_change"


@dataclass(frozen=True, slots=True)
class ScoredDay:
    """One day of one metric. `usual` is in the metric's unit; `spread` is on the metric's
    scale (the unit for linear metrics, log units for HRV and steps)."""

    day: date
    metric: Metric
    value: float
    status: DayStatus
    scale: str = "linear"
    usual: float | None = None
    spread: float | None = None
    history: int = 0
    z: float | None = None

    def band(self, width: float) -> tuple[float, float] | None:
        """The usual range, `width` spreads either side, in the metric's unit."""
        if self.usual is None or self.spread is None:
            return None
        if self.scale == "log":
            return self.usual * math.exp(-width * self.spread), self.usual * math.exp(
                width * self.spread
            )
        return self.usual - width * self.spread, self.usual + width * self.spread


def to_scale(value: float, scale: str) -> float:
    return math.log(max(value, 1e-9)) if scale == "log" else value


def from_scale(value: float, scale: str) -> float:
    return math.exp(value) if scale == "log" else value


def score(series: Series, metric: Metric, rules: Rules) -> list[ScoredDay]:
    """Score every day of one person's series for one metric, in calendar order."""
    metric_rules, base = rules.metrics[metric], rules.baseline
    scale = metric_rules.scale
    history: deque[tuple[date, float]] = deque()
    previous: Observation | None = None
    washout_until: date | None = None
    scored: list[ScoredDay] = []
    for day in sorted(series):
        obs = series[day]
        if previous is not None:
            if base.device_reset and obs.device != previous.device:
                history.clear()  # a new device starts a new baseline
            if base.travel_washout_days and obs.timezone != previous.timezone:
                washout_until = day + timedelta(base.travel_washout_days - 1)
        previous = obs
        while history and history[0][0] < day - timedelta(base.window_days):
            history.popleft()

        if not obs.plausible:
            scored.append(ScoredDay(day, metric, obs.value, DayStatus.IMPLAUSIBLE, scale))
            continue
        if washout_until is not None and day <= washout_until:
            scored.append(ScoredDay(day, metric, obs.value, DayStatus.TIME_ZONE_CHANGE, scale))
            continue
        value = to_scale(obs.value, scale)
        if len(history) < base.min_history_days:
            status = DayStatus.WARMING_UP
            scored.append(ScoredDay(day, metric, obs.value, status, scale, history=len(history)))
        else:
            values = [v for _, v in history]
            centre = statistics.median(values)
            mad = statistics.median(abs(v - centre) for v in values)
            spread = max(MAD_TO_SD * mad, metric_rules.spread_floor)
            scored.append(
                ScoredDay(
                    day=day,
                    metric=metric,
                    value=obs.value,
                    status=DayStatus.SCORED,
                    scale=scale,
                    usual=from_scale(centre, scale),
                    spread=spread,
                    history=len(values),
                    z=(value - centre) / spread,
                )
            )
        history.append((day, value))
    return scored


def score_person(metrics: dict[Metric, Series], rules: Rules) -> dict[Metric, list[ScoredDay]]:
    """Score every metric of one person."""
    return {metric: score(series, metric, rules) for metric, series in metrics.items()}
