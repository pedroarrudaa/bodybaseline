"""How values are written for people: one place, so the report, findings and advice agree."""

from __future__ import annotations

from bodybaseline.daily import Metric


def value(metric: Metric, amount: float) -> str:
    if metric is Metric.SLEEP_DURATION:
        hours, minutes = divmod(round(amount), 60)
        return f"{hours} h {minutes:02d} min"
    if metric is Metric.STEPS:
        return f"{round(amount):,} steps"
    if metric is Metric.HRV_RMSSD:
        return f"{amount:.0f} ms"
    return f"{amount:.0f} bpm"


def change(metric: Metric, amount: float, usual: float, scale: str) -> str:
    """The difference from the usual level: absolute for linear metrics, relative for log ones."""
    if scale == "log":
        percent = (amount / usual - 1) * 100
        return f"{abs(percent):.0f} % {'higher' if percent > 0 else 'lower'}"
    difference = amount - usual
    direction = "more" if difference > 0 else "less"
    if metric is Metric.SLEEP_DURATION:
        return f"{abs(difference):.0f} min {direction}"
    if metric is Metric.RESTING_HEART_RATE:
        return f"{abs(difference):.0f} bpm {'higher' if difference > 0 else 'lower'}"
    return f"{abs(difference):.0f} {metric.unit} {direction}"
