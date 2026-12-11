"""A one-person HTML report of what bodybaseline decided on one day, and why.

It is written for the team that builds a product on bodybaseline, not for the person wearing the
device. From the top: the decision and the path that led to it, what the person would be shown,
the findings and the numbers behind them, the data the engine had, and the JSON a product
receives. Everything on the page is what was known on the report's day; later data is left out.

The page is a single self-contained file (no network, no scripts from elsewhere), so it can be
opened offline or attached. Every value in a chart is also in its table view.
"""

from __future__ import annotations

import html
import json
import math
from collections.abc import Sequence
from datetime import date, timedelta

from bodybaseline import display
from bodybaseline.advice import (
    ADVICE,
    ESCALATION,
    FALLBACK,
    NO_CONSENT,
    NO_FINDINGS,
    Advice,
    ongoing,
)
from bodybaseline.baseline import DayStatus, ScoredDay
from bodybaseline.daily import DEFINITIONS, Metric, Series
from bodybaseline.findings import Analysis, Finding, find
from bodybaseline.rules import Rules
from bodybaseline.safety import RedFlag, SafetyRules
from bodybaseline.synth import Truth

WIDTH, HEIGHT = 880, 210
LEFT, RIGHT, TOP, BOTTOM = 56, 16, 22, 30
BAND_WIDTH = 2.0  # the shaded usual range is this many spreads either side of the usual level
ORDER = (Metric.RESTING_HEART_RATE, Metric.HRV_RMSSD, Metric.SLEEP_DURATION, Metric.STEPS)
WINDOW_DAYS = 56  # days shown in the charts, ending on the report's day

STYLE = """
.viz-root {
  color-scheme: light;
  --page: #f9f9f9; --surface-1: #ffffff; --surface-2: #f3f3f3; --text-primary: #191919;
  --text-secondary: #666666; --grid: #e7e7e7; --axis: #c2c2c2; --border: rgba(11,11,11,0.10);
  --series-1: #257de0; --band: rgba(37,125,224,0.10); --warning: #fbb315;
  --warning-wash: rgba(251,179,21,0.18); --critical: #dc3c3d; --truth: #c2c2c2;
  --shadow: 0 1px 2px rgba(0,0,0,0.04), 0 2px 8px rgba(0,0,0,0.04);
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --page: #0b0b0b; --surface-1: #191919; --surface-2: #222222; --text-primary: #efefef;
    --text-secondary: #9c9c9c; --grid: #303030; --axis: #474747;
    --border: rgba(255,255,255,0.10); --series-1: #338ced; --band: rgba(51,140,237,0.14);
    --warning-wash: rgba(251,179,21,0.16); --truth: #474747; --shadow: none;
  }
}
:root[data-theme="dark"] .viz-root {
  color-scheme: dark;
  --page: #0b0b0b; --surface-1: #191919; --surface-2: #222222; --text-primary: #efefef;
  --text-secondary: #9c9c9c; --grid: #303030; --axis: #474747;
  --border: rgba(255,255,255,0.10); --series-1: #338ced; --band: rgba(51,140,237,0.14);
  --warning-wash: rgba(251,179,21,0.16); --truth: #474747; --shadow: none;
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root { background: var(--page); color: var(--text-primary); min-height: 100vh;
  font: 15px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; padding: 40px 20px 56px; }
main { max-width: 1000px; margin: 0 auto; }
h1 { font-size: 30px; line-height: 1.2; font-weight: 650; margin: 4px 0 8px;
  letter-spacing: -0.01em; }
h2 { font-size: 19px; font-weight: 650; margin: 0 0 4px; }
h3 { font-size: 16px; font-weight: 600; margin: 0; }
p { margin: 0 0 8px; }
code, pre { font: 12.5px/1.5 ui-monospace, "SF Mono", Menlo, Consolas, monospace; }
.eyebrow { font-size: 12px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase;
  color: var(--text-secondary); }
.muted, figcaption { color: var(--text-secondary); }
.meta { color: var(--text-secondary); margin: 0 0 16px; }
.notice { font-size: 13px; color: var(--text-secondary); border-left: 3px solid var(--axis);
  padding: 2px 0 2px 12px; margin: 0 0 32px; }
section { margin-top: 40px; }
.lead { color: var(--text-secondary); margin: 0 0 16px; max-width: 760px; }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 20px; margin-bottom: 12px; box-shadow: var(--shadow); }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600;
  padding: 2px 10px; border-radius: 999px; background: var(--surface-2);
  color: var(--text-primary); white-space: nowrap; }
.chip.critical { background: var(--critical); color: #ffffff; }
.chip.warning { background: var(--warning); color: #0b0b0b; }
.chip.finding { background: var(--warning-wash); }
.decision { padding: 24px; }
.decision.critical { border: 2px solid var(--critical); }
.decision.warning { border: 2px solid var(--warning); }
.verdict { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 4px; }
.verdict h2 { font-size: 22px; margin: 0; }
.steps { list-style: none; padding: 0; margin: 20px 0 0; display: grid;
  grid-template-columns: repeat(4, 1fr); gap: 12px; counter-reset: step; }
.step { position: relative; border: 1px solid var(--border); border-radius: 10px;
  padding: 12px 14px; background: var(--surface-1); }
.step + .step::before { content: "\\2192"; position: absolute; left: -12px; top: 14px;
  width: 12px; text-align: center; color: var(--text-secondary); font-size: 13px; }
.step .label { display: block; font-size: 12px; color: var(--text-secondary);
  margin-bottom: 4px; }
.step .label::before { counter-increment: step; content: counter(step) ". "; }
.step .result { display: block; font-weight: 600; }
.step .detail { display: block; font-size: 13px; color: var(--text-secondary); margin-top: 2px; }
.step.decided { border: 2px solid var(--text-primary); padding: 11px 13px; }
.step.decided.critical { border-color: var(--critical); }
.step.decided.warning { border-color: var(--warning); }
.step.skipped { background: var(--surface-2); }
.step.skipped .result { font-weight: 500; color: var(--text-secondary); }
.message { font-size: 16px; line-height: 1.6; }
.message p { margin: 0 0 12px; max-width: 760px; }
.message ul { margin: 0 0 12px; padding-left: 20px; }
.cite { display: inline-block; font-size: 12px; font-weight: 600; line-height: 18px;
  padding: 0 7px; margin-left: 6px; border-radius: 999px; background: var(--warning-wash);
  color: var(--text-primary); text-decoration: none; vertical-align: 1px; }
.cite:hover, .cite:focus { outline: 1px solid var(--text-secondary); }
.removed ul { margin: 6px 0 0; padding-left: 20px; font-size: 14px; }
.finding-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap;
  margin-bottom: 6px; }
.finding .facts { font-size: 13px; color: var(--text-secondary); margin-bottom: 8px; }
.finding:target { outline: 2px solid var(--series-1); outline-offset: 2px; }
table { border-collapse: collapse; width: 100%; font-size: 13px;
  font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--grid); }
th { color: var(--text-secondary); font-weight: 500; }
td.num, th.num { text-align: right; }
details { margin-top: 10px; }
summary { cursor: pointer; color: var(--text-secondary); font-size: 13px; }
pre { background: var(--surface-2); border-radius: 8px; padding: 12px 14px; margin: 10px 0 0;
  max-height: 480px; overflow: auto; }
figure { margin: 0; }
.metric-head { display: flex; justify-content: space-between; align-items: baseline;
  gap: 12px; flex-wrap: wrap; margin-bottom: 4px; }
.chart { position: relative; }
.chart svg { display: block; width: 100%; height: auto; overflow: visible; }
.chart svg text { font: 12px system-ui, -apple-system, "Segoe UI", sans-serif; }
.tick { fill: var(--text-secondary); font-variant-numeric: tabular-nums; }
.gridline { stroke: var(--grid); stroke-width: 1; }
.baseline { stroke: var(--axis); stroke-width: 1; }
.value-line { fill: none; stroke: var(--series-1); stroke-width: 2; stroke-linejoin: round;
  stroke-linecap: round; }
.band { fill: var(--band); }
.usual { fill: none; stroke: var(--text-secondary); stroke-width: 1.5; stroke-dasharray: 6 4; }
.span { fill: var(--warning-wash); }
.span-label { fill: var(--text-primary); font-weight: 600; }
.evidence { fill: var(--series-1); stroke: var(--surface-1); stroke-width: 2; }
.event { stroke: var(--text-secondary); stroke-width: 1.5; stroke-dasharray: 6 4; }
.event-label, .truth-label { fill: var(--text-secondary); }
.truth { fill: var(--truth); }
.excluded { fill: var(--surface-1); stroke: var(--text-secondary); stroke-width: 1.5; }
.crosshair { stroke: var(--text-secondary); stroke-width: 1; visibility: hidden; }
.hit { fill: transparent; cursor: crosshair; }
.hit:focus { outline: 2px solid var(--series-1); outline-offset: 2px; }
.tooltip { position: absolute; pointer-events: none; visibility: hidden; z-index: 2;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px;
  padding: 8px 10px; font-size: 13px; min-width: 170px;
  box-shadow: 0 2px 8px rgba(0,0,0,0.12); }
.tooltip strong { display: block; font-size: 15px; }
.tooltip .key { display: inline-block; width: 12px; height: 2px; background: var(--series-1);
  vertical-align: middle; margin-right: 6px; }
.legend { display: flex; gap: 16px; flex-wrap: wrap; font-size: 13px;
  color: var(--text-secondary); margin: 0 0 12px; }
.legend svg { vertical-align: middle; margin-right: 4px; }
footer { margin-top: 40px; font-size: 13px; color: var(--text-secondary); max-width: 760px; }
@media (max-width: 720px) {
  .steps { grid-template-columns: 1fr; }
  .step + .step::before { content: "\\2193"; left: 0; right: 0; top: -14px; width: auto; }
  h1 { font-size: 24px; }
}
"""

SCRIPT = """
document.querySelectorAll('.chart').forEach(function (chart) {
  var points = JSON.parse(chart.querySelector('script[type="application/json"]').textContent);
  var svg = chart.querySelector('svg');
  var hit = chart.querySelector('.hit');
  var line = chart.querySelector('.crosshair');
  var tip = chart.querySelector('.tooltip');
  var index = points.length - 1;
  function rows(p) {
    var parts = [['strong', p.value], ['div', p.day], ['div', 'usual ' + p.usual],
                 ['div', p.range], ['div', p.status]];
    tip.replaceChildren();
    parts.forEach(function (part, i) {
      var el = document.createElement(part[0]);
      if (i === 0) { var key = document.createElement('span'); key.className = 'key';
        el.appendChild(key); }
      el.appendChild(document.createTextNode(part[1]));
      if (i > 0) { el.className = 'muted'; }
      tip.appendChild(el);
    });
  }
  function show(i) {
    index = Math.max(0, Math.min(points.length - 1, i));
    var p = points[index];
    line.setAttribute('x1', p.x); line.setAttribute('x2', p.x);
    line.style.visibility = 'visible';
    rows(p);
    var scale = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
    var left = p.x * scale + 12;
    if (left + 190 > chart.clientWidth) { left = p.x * scale - 190; }
    tip.style.left = left + 'px'; tip.style.top = '8px'; tip.style.visibility = 'visible';
  }
  function hide() { line.style.visibility = 'hidden'; tip.style.visibility = 'hidden'; }
  function nearest(clientX) {
    var box = svg.getBoundingClientRect();
    var x = (clientX - box.left) * svg.viewBox.baseVal.width / box.width;
    var best = 0;
    points.forEach(function (p, i) {
      if (Math.abs(p.x - x) < Math.abs(points[best].x - x)) { best = i; }
    });
    return best;
  }
  hit.addEventListener('pointermove', function (e) { show(nearest(e.clientX)); });
  hit.addEventListener('pointerleave', hide);
  hit.addEventListener('focus', function () { show(index); });
  hit.addEventListener('blur', hide);
  hit.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowLeft') { show(index - 1); e.preventDefault(); }
    if (e.key === 'ArrowRight') { show(index + 1); e.preventDefault(); }
  });
});
"""

STATUS_TEXT = {
    DayStatus.SCORED: "scored against the usual range",
    DayStatus.WARMING_UP: "warming up: not enough history yet",
    DayStatus.TIME_ZONE_CHANGE: "after a time-zone change: left out",
    DayStatus.IMPLAUSIBLE: "implausible reading: left out",
}


def _e(text: object) -> str:
    return html.escape(str(text), quote=True)


def _day(day: date, year: bool = True) -> str:
    """`21 Feb 2026`, the same in every locale."""
    return f"{day.day} {day:%b}" + (f" {day.year}" if year else "")


def _period(start: date, end: date) -> str:
    if start == end:
        return _day(start)
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{_day(end)}"
    return f"{_day(start, start.year != end.year)} – {_day(end)}"


def _nice_step(span: float, count: int) -> float:
    """The round step (1, 2, 2.5 or 5 times a power of ten) closest to span / count."""
    raw = span / max(count, 1) if span > 0 else 1.0
    power = 10 ** math.floor(math.log10(raw))
    return min((f * power for f in (1, 2, 2.5, 5, 10)), key=lambda step: abs(step - raw))


def _ticks(low: float, high: float, count: int = 4) -> list[float]:
    """Round ticks that cover low..high; the chart's range is extended to the outer ticks."""
    step = _nice_step(high - low, count)
    first, last = math.floor(low / step), math.ceil(high / step)
    return [round(i * step, 6) for i in range(first, last + 1)]


def _tick_label(metric: Metric, value: float, top: float) -> str:
    if metric is Metric.SLEEP_DURATION:
        return f"{value / 60:g} h"
    if metric is Metric.STEPS:
        return f"{value / 1000:g}K" if top >= 10_000 and value else f"{value:,.0f}"
    return f"{value:g}"


def _day_ticks(first: date, last: date) -> list[tuple[date, str]]:
    """Mondays for a short period, first days of the month for a long one."""
    span = (last - first).days
    if span > 120:
        ticks, month = [], date(first.year, first.month, 1)
        while month <= last:
            if month >= first:
                ticks.append((month, f"{month:%b}"))
            month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
        return ticks
    step = 7 if span <= 63 else 14
    monday = first + timedelta(days=(7 - first.weekday()) % 7)
    return [(d, _day(d, year=False)) for d in _dates(monday, last, step)]


def _dates(start: date, end: date, step: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(0, (end - start).days + 1, step)]


class _Frame:
    """Maps days and values to SVG coordinates for one chart."""

    def __init__(self, first: date, last: date, low: float, high: float):
        self.first, self.days = first, max((last - first).days, 1)
        self.low, self.high = low, high
        self.width = WIDTH - LEFT - RIGHT
        self.height = HEIGHT - TOP - BOTTOM

    def x(self, day: date) -> float:
        return round(LEFT + (day - self.first).days / self.days * self.width, 1)

    def y(self, value: float) -> float:
        share = (value - self.low) / (self.high - self.low)
        return round(TOP + (1 - share) * self.height, 1)

    @property
    def day_width(self) -> float:
        return self.width / self.days


def _band(day: ScoredDay) -> tuple[float, float]:
    band = day.band(BAND_WIDTH)
    if band is None:
        raise ValueError(f"{day.day} has no baseline")
    return band


def _runs_of(days: Sequence[ScoredDay]) -> list[list[ScoredDay]]:
    """Consecutive scored days (a gap of one missing day is bridged)."""
    found: list[list[ScoredDay]] = []
    for d in days:
        if d.usual is None:
            continue
        if found and (d.day - found[-1][-1].day).days <= 2:
            found[-1].append(d)
        else:
            found.append([d])
    return found


def _chart(
    metric: Metric,
    days: list[ScoredDay],
    series: Series,
    findings: list[tuple[str, Finding]],
    first: date,
    last: date,
    truth: Truth | None,
) -> str:
    plotted = [d for d in days if d.status is not DayStatus.IMPLAUSIBLE]
    if not plotted:
        return f"<p class='muted'>No plausible {metric.label} values in this period.</p>"
    extents = [d.value for d in plotted]
    for d in plotted:
        band = d.band(BAND_WIDTH)
        if band:
            extents += list(band)
    low, high = min(extents), max(extents)
    pad = (high - low) * 0.08 or 1.0
    low, high = max(0.0, low - pad), high + pad
    if metric is Metric.SLEEP_DURATION:  # whole and half hours, not fractions of 100 minutes
        ticks = [t * 60 for t in _ticks(low / 60, high / 60)]
    else:
        ticks = _ticks(low, high)
    low, high = min(low, ticks[0]), max(high, ticks[-1])
    frame = _Frame(first, last, low, high)
    parts: list[str] = []

    # Finding spans sit behind everything, with their number at the top.
    for number, finding in findings:
        x0 = frame.x(max(finding.start, first)) - frame.day_width / 2
        x1 = frame.x(min(finding.end, last)) + frame.day_width / 2
        parts.append(
            f"<rect class='span' x='{x0:.1f}' y='{TOP}' width='{x1 - x0:.1f}' "
            f"height='{frame.height}'><title>{_e(number)}: {_e(finding.summary)}</title></rect>"
            f"<text class='span-label' x='{x0 + 3:.1f}' y='{TOP - 6}'>&#9650; {_e(number)}</text>"
        )
    for tick in ticks:
        y = frame.y(tick)
        parts.append(
            f"<line class='gridline' x1='{LEFT}' x2='{WIDTH - RIGHT}' y1='{y}' y2='{y}'/>"
            f"<text class='tick' x='{LEFT - 8}' y='{y + 4}' text-anchor='end'>"
            f"{_e(_tick_label(metric, tick, high))}</text>"
        )
    bottom = TOP + frame.height
    parts.append(
        f"<line class='baseline' x1='{LEFT}' x2='{WIDTH - RIGHT}' y1='{bottom}' y2='{bottom}'/>"
    )
    for day, label in _day_ticks(first, last):
        parts.append(
            f"<text class='tick' x='{frame.x(day)}' y='{bottom + 18}' text-anchor='middle'>"
            f"{_e(label)}</text>"
        )

    # The usual range and the usual level, for every stretch of scored days.
    for run in _runs_of(plotted):
        bands = [(d, _band(d)) for d in run]
        upper = [(frame.x(d.day), frame.y(high)) for d, (_, high) in bands]
        lower = [(frame.x(d.day), frame.y(low)) for d, (low, _) in bands]
        polygon = " ".join(f"{x},{y}" for x, y in upper + lower[::-1])
        parts.append(f"<polygon class='band' points='{polygon}'/>")
        usual = " ".join(f"{frame.x(d.day)},{frame.y(d.usual or 0.0)}" for d in run)
        parts.append(f"<polyline class='usual' points='{usual}'/>")

    # Device and time-zone changes inside the period, as labelled reference lines.
    previous = None
    for day in sorted(series):
        obs = series[day]
        if previous is not None and first <= day <= last:
            label = None
            if obs.device != previous.device:
                label = f"new device: {obs.device}"
            elif obs.timezone != previous.timezone:
                label = f"time zone: {obs.timezone}"
            if label:
                x = frame.x(day)
                parts.append(
                    f"<line class='event' x1='{x}' x2='{x}' y1='{TOP}' y2='{bottom}'/>"
                    f"<text class='event-label' x='{x + 4}' y='{bottom - 6}'>{_e(label)}</text>"
                )
        previous = obs

    # The values: a 2px line, broken where a day is missing.
    path, last_day = [], None
    for d in plotted:
        command = "L" if last_day is not None and (d.day - last_day).days == 1 else "M"
        path.append(f"{command}{frame.x(d.day)},{frame.y(d.value)}")
        last_day = d.day
    parts.append(f"<path class='value-line' d='{' '.join(path)}'/>")
    for d in plotted:
        if d.status is DayStatus.TIME_ZONE_CHANGE:
            parts.append(
                f"<circle class='excluded' cx='{frame.x(d.day)}' cy='{frame.y(d.value)}' r='4'/>"
            )
    # The data points behind each finding, on top of the line.
    behind = {e.day for _, f in findings for e in f.evidence if e.metric is metric}
    for d in plotted:
        if d.day in behind:
            parts.append(
                f"<circle class='evidence' cx='{frame.x(d.day)}' cy='{frame.y(d.value)}' r='4'/>"
            )

    height = HEIGHT
    if truth is not None:
        shown = [s for s in truth.scenarios if s.start <= last and s.end >= first]
        for scenario in shown:
            x0 = frame.x(max(scenario.start, first)) - frame.day_width / 2
            x1 = frame.x(min(scenario.end, last)) + frame.day_width / 2
            y = HEIGHT + 2
            name = scenario.kind.replace("_", " ")
            # Near the right edge the label ends at the bar instead of starting at it.
            right = x0 > WIDTH - RIGHT - 160
            text_x, anchor = (x1, "end") if right else (x0, "start")
            parts.append(
                f"<rect class='truth' x='{x0:.1f}' y='{y}' width='{x1 - x0:.1f}' height='6' "
                f"rx='3'/><text class='truth-label' x='{text_x:.1f}' y='{y + 20}' "
                f"text-anchor='{anchor}'>truth: {_e(name)}</text>"
            )
        if shown:
            height = HEIGHT + 28

    points = [
        {
            "x": frame.x(d.day),
            "day": d.day.isoformat(),
            "value": display.value(metric, d.value),
            "usual": display.value(metric, d.usual) if d.usual is not None else "not yet known",
            "range": (
                f"{d.z:+.1f} spreads from usual" if d.z is not None else "no score for this day"
            ),
            "status": STATUS_TEXT[d.status],
        }
        for d in plotted
    ]
    data = json.dumps(points).replace("</", "<\\/")
    hit = (
        f"<rect class='hit' x='{LEFT}' y='{TOP}' width='{frame.width}' height='{frame.height}' "
        f"tabindex='0' role='img' aria-label='{_e(metric.label)} chart. Use the left and right "
        f"arrow keys to read each day.'/>"
    )
    crosshair = f"<line class='crosshair' x1='0' x2='0' y1='{TOP}' y2='{bottom}'/>"
    return (
        f"<div class='chart'><svg viewBox='0 0 {WIDTH} {height}' role='group' "
        f"aria-label='{_e(metric.label)} by day'>{''.join(parts)}{crosshair}{hit}</svg>"
        f"<div class='tooltip' role='status'></div>"
        f"<script type='application/json'>{data}</script></div>"
    )


def _table(metric: Metric, days: list[ScoredDay]) -> str:
    rows = "".join(
        f"<tr><td>{d.day}</td><td class='num'>{_e(display.value(metric, d.value))}</td>"
        f"<td class='num'>{_e(display.value(metric, d.usual)) if d.usual is not None else '-'}"
        f"</td><td class='num'>{f'{d.z:+.1f}' if d.z is not None else '-'}</td>"
        f"<td>{_e(STATUS_TEXT[d.status])}</td></tr>"
        for d in days
    )
    return (
        "<details><summary>Table view</summary><table><thead><tr><th>day</th>"
        "<th class='num'>value</th><th class='num'>usual</th><th class='num'>spreads</th>"
        f"<th>status</th></tr></thead><tbody>{rows}</tbody></table></details>"
    )


def _legend(has_truth: bool) -> str:
    items = [
        "<span><svg width='18' height='8'><line x1='1' x2='17' y1='4' y2='4' "
        "stroke='var(--series-1)' stroke-width='2'/></svg>value</span>",
        "<span><svg width='18' height='10'><rect width='18' height='10' "
        f"fill='var(--band)'/></svg>usual range (&#177;{BAND_WIDTH:g} spreads)</span>",
        "<span><svg width='18' height='8'><line x1='1' x2='17' y1='4' y2='4' "
        "stroke='var(--text-secondary)' stroke-width='1.5' stroke-dasharray='6 4'/></svg>"
        "usual level</span>",
        "<span><svg width='18' height='10'><rect width='18' height='10' "
        "fill='var(--warning-wash)'/></svg>&#9650; finding</span>",
        "<span><svg width='12' height='12'><circle cx='6' cy='6' r='4' fill='var(--series-1)' "
        "stroke='var(--surface-1)' stroke-width='2'/></svg>data point behind a finding</span>",
        "<span><svg width='12' height='12'><circle cx='6' cy='6' r='4' fill='var(--surface-1)' "
        "stroke='var(--text-secondary)' stroke-width='1.5'/></svg>left out after a "
        "time-zone change</span>",
    ]
    if has_truth:
        items.append(
            "<span><svg width='18' height='6'><rect width='18' height='6' rx='3' "
            "fill='var(--truth)'/></svg>known scenario (synthetic data)</span>"
        )
    return f"<div class='legend'>{''.join(items)}</div>"


def _evidence(finding: Finding) -> str:
    rows = "".join(
        f"<tr><td>{e.day}</td><td>{_e(e.metric.label)}</td>"
        f"<td class='num'>{_e(display.value(e.metric, e.value))}</td>"
        f"<td class='num'>{_e(display.value(e.metric, e.usual))}</td>"
        f"<td class='num'>{e.z:+.1f}</td></tr>"
        for e in finding.evidence
    )
    return (
        "<table><thead><tr><th>day</th><th>metric</th><th class='num'>value</th>"
        "<th class='num'>usual</th><th class='num'>spreads</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _cite(finding_id: str, numbers: dict[str, str]) -> str:
    number = numbers.get(finding_id)
    if number is None:
        return f"<span class='cite'>{_e(finding_id)}</span>"
    return f"<a class='cite' href='#{number}' title='{_e(finding_id)}'>{number}</a>"


def _title(finding: Finding) -> str:
    return finding.label.replace("_", " ").capitalize()


def _finding_chips(findings: Sequence[Finding], numbers: dict[str, str]) -> str:
    return " ".join(
        f"<a class='cite' href='#{numbers[f.id]}' title='{_e(f.id)}'>{numbers[f.id]}</a> "
        f"{_e(_title(f).lower())}"
        for f in findings
        if f.id in numbers
    )


def _failed(advice: Advice) -> bool:
    return advice.note.startswith("model call failed")


def _verdict(advice: Advice, lookback: int) -> tuple[str, str, str]:
    """(tone, chip, headline) for the decision."""
    count = len(advice.findings)
    if advice.kind == ESCALATION:
        return (
            "critical",
            "<span class='chip critical'>&#9888; Escalate</span>",
            ("A red flag is present: the person is told to talk to a doctor"),
        )
    if advice.kind == NO_FINDINGS:
        return (
            "",
            "<span class='chip'>No change</span>",
            (f"No lasting change in the last {lookback} days: a fixed message, no advice"),
        )
    if advice.kind == ADVICE:
        found = f"{count} finding" + ("s" if count != 1 else "")
        return (
            "",
            "<span class='chip'>Advice</span>",
            (f"Advice written from {found}, and every sentence checked"),
        )
    if advice.note == NO_CONSENT:
        reason = "the person has no consent in force for model advice"
    elif not advice.model:
        reason = "no model was configured"
    elif _failed(advice):
        reason = "the model call failed"
    else:
        reason = "the checks rejected the model's answer"
    return (
        "warning",
        "<span class='chip warning'>&#9888; Fallback</span>",
        (f"The fixed fallback message, because {reason}"),
    )


def _steps(advice: Advice, lookback: int, numbers: dict[str, str]) -> str:
    """The four steps of the decision; the one that decided is marked, later ones are skipped."""
    kind, flags = advice.kind, advice.red_flags
    if flags:
        flag_result = f"{len(flags)} present"
        flag_detail = "; ".join(_e(f.rule.describe()) for f in flags)
    else:
        flag_result, flag_detail = "None", "Checked first, before anything else"
    found = (
        (f"{len(advice.findings)}", _finding_chips(advice.findings, numbers))
        if advice.findings
        else ("None", "Nothing for the model to write about")
    )
    if kind in (ESCALATION, NO_FINDINGS):
        model = ("Not asked", "")
    elif advice.note == NO_CONSENT:
        model = ("No consent", "No consent in force at the time of the call, so no model was asked")
    elif not advice.model:
        model = ("Not configured", "Run with --replay or --backend to ask one")
    elif _failed(advice):
        model = ("Call failed", _e(advice.note.removeprefix("model call failed: ")))
    else:
        model = (
            _e(advice.model),
            f"{advice.input_tokens:,} input and {advice.output_tokens:,} output tokens, "
            f"{advice.seconds:.1f} s",
        )
    if advice.consent and kind not in (ESCALATION, NO_FINDINGS):
        given = advice.consent
        on = f"Asked on the consent given {given.at.date()} (text {_e(given.text_version)})"
        model = (model[0], f"{model[1]}. {on}" if model[1] else on)
    if kind == ADVICE:
        total = len(advice.sentences) + len(advice.dropped)
        checks = (
            f"{len(advice.sentences)} of {total} sentences kept",
            "Each cites a finding, uses only its numbers, and has no forbidden content",
        )
    elif kind == FALLBACK and advice.model and not _failed(advice):
        checks = ("Answer rejected", _e(advice.note))
    else:
        checks = ("Not reached", "")

    if kind == ESCALATION:
        decided = 0
    elif kind == NO_FINDINGS:
        decided = 1
    elif kind == FALLBACK and (not advice.model or _failed(advice)):
        decided = 2
    else:
        decided = 3
    tone = {ESCALATION: " critical", FALLBACK: " warning"}.get(kind, "")
    rows = [
        ("Red flags", flag_result, flag_detail),
        (f"Findings in the last {lookback} days", *found),
        ("Model", *model),
        ("Checks on the answer", *checks),
    ]
    items = []
    for i, (label, result, detail) in enumerate(rows):
        state = " decided" + tone if i == decided else (" skipped" if i > decided else "")
        if i > decided:
            result, detail = "Not reached", ""
        detail_html = f"<span class='detail'>{detail}</span>" if detail else ""
        items.append(
            f"<li class='step{state}'><span class='label'>{_e(label)}</span>"
            f"<span class='result'>{result}</span>{detail_html}</li>"
        )
    return f"<ol class='steps'>{''.join(items)}</ol>"


def _message(advice: Advice, numbers: dict[str, str]) -> str:
    if advice.kind == ADVICE:
        body = "".join(
            f"<p>{_e(s.text)}{''.join(_cite(i, numbers) for i in s.finding_ids)}</p>"
            for s in advice.sentences
        )
    elif advice.kind == FALLBACK:
        intro, *summaries = advice.text.split("\n")
        items = "".join(f"<li>{_e(s.removeprefix('- '))}</li>" for s in summaries)
        body = f"<p>{_e(intro)}</p>" + (f"<ul>{items}</ul>" if items else "")
    else:
        body = f"<p>{_e(advice.text)}</p>"
    removed = ""
    if advice.dropped:
        rows = "".join(
            f"<li>&ldquo;{_e(d.text)}&rdquo; &mdash; {_e(d.reason)}</li>" for d in advice.dropped
        )
        removed = (
            f"<details class='removed' open><summary>Removed by the checks "
            f"({len(advice.dropped)})</summary><ul>{rows}</ul></details>"
        )
    return f"<div class='card message'>{body}{removed}</div>"


def _finding_card(number: str, finding: Finding, still: bool) -> str:
    facts = [
        _period(finding.start, finding.end),
        f"{finding.days} day" + ("s" if finding.days != 1 else ""),
        f"confirmed {_day(finding.confirmed_on)}",
        f"strength {finding.strength:.1f} spreads",
        "may still be going on" if still else "ended",
    ]
    return (
        f"<div class='card finding' id='{number}'><div class='finding-head'>"
        f"<span class='chip finding'>&#9650; {number}</span><h3>{_e(_title(finding))}</h3>"
        f"<code class='muted'>{_e(finding.id)}</code></div>"
        f"<div class='facts'>{' &middot; '.join(_e(f) for f in facts)}</div>"
        f"<p>{_e(finding.summary)}</p>{_evidence(finding)}</div>"
    )


def _flag_card(flag: RedFlag) -> str:
    placeholder = " &middot; placeholder threshold" if flag.rule.placeholder else ""
    values = ", ".join(
        f"{_day(d, False)}: {display.value(flag.rule.metric, v)}" for d, v in flag.values
    )
    return (
        "<div class='card finding'><div class='finding-head'><span class='chip critical'>"
        f"&#9888; Red flag</span><h3>{_e(flag.rule.describe().capitalize())}</h3>"
        f"<code class='muted'>{_e(flag.rule.id)}</code></div>"
        f"<div class='facts'>{_e(_period(flag.start, flag.end))} &middot; confirmed "
        f"{_e(_day(flag.confirmed_on))}{placeholder}</div><p>{_e(values)}</p></div>"
    )


def render(
    analysis: Analysis,
    series: dict[Metric, Series],
    rules: Rules,
    safety_rules: SafetyRules,
    advice: Advice,
    truth: Truth | None = None,
    window_days: int = WINDOW_DAYS,
) -> str:
    """The report for one person on `advice.as_of`, as a complete HTML page."""
    as_of = advice.as_of
    scored = {m: [d for d in days if d.day <= as_of] for m, days in analysis.scored.items()}
    every_day = [d.day for days in scored.values() for d in days]
    if not every_day:
        raise ValueError(f"{analysis.person_id} has no data up to {as_of}")
    start = min(every_day)
    first = max(start, as_of - timedelta(days=window_days - 1))

    known = find(analysis.person_id, scored, rules)
    known += [f for f in advice.findings if f.id not in {k.id for k in known}]
    numbered = [(f"F{i}", f) for i, f in enumerate(known, start=1)]
    numbers = {f.id: n for n, f in numbered}
    recent = {f.id for f in advice.findings}
    lookback = safety_rules.lookback_days

    tone, chip, headline = _verdict(advice, lookback)
    decision = (
        f"<div class='card decision {tone}'><div class='verdict'>{chip}<h2>{_e(headline)}</h2>"
        f"</div>{_steps(advice, lookback, numbers)}</div>"
    )

    flags = "".join(_flag_card(f) for f in advice.red_flags)
    cards = "".join(
        _finding_card(n, f, ongoing(f, scored, as_of)) for n, f in numbered if f.id in recent
    )
    if not cards and not flags:
        cards = (
            f"<div class='card'><p class='muted'>No finding in the last {lookback} days.</p></div>"
        )
    earlier = [(n, f) for n, f in numbered if f.id not in recent]
    if earlier:
        rows = "".join(
            f"<li>{n} {_e(_title(f))}, {_e(_period(f.start, f.end))}</li>" for n, f in earlier
        )
        cards += (
            f"<details><summary>Earlier findings, before the last {lookback} days "
            f"({len(earlier)})</summary><ul>{rows}</ul></details>"
        )

    charts = []
    for metric in ORDER:
        days = [d for d in scored.get(metric, []) if d.day >= first]
        if not days:
            continue
        mine = [(n, f) for n, f in numbered if metric in f.metrics and f.end >= first]
        implausible = sum(1 for d in days if d.status is DayStatus.IMPLAUSIBLE)
        caption = f"{DEFINITIONS[metric].capitalize()}. {len(days)} days with data"
        if implausible:
            reading = "reading" if implausible == 1 else "readings"
            caption += f", {implausible} implausible {reading} not drawn"
        chart = _chart(metric, days, series.get(metric, {}), mine, first, as_of, truth)
        charts.append(
            f"<div class='card'><div class='metric-head'>"
            f"<h3>{_e(metric.label.capitalize())}</h3></div><figure>{chart}"
            f"<figcaption>{_e(caption)}.</figcaption></figure>{_table(metric, days)}</div>"
        )

    payload = json.dumps(advice.as_dict(), indent=2, ensure_ascii=False)
    shown_days = (as_of - first).days + 1
    history = (as_of - start).days + 1
    title = f"{analysis.person_id} on {_day(as_of)}"
    placeholders = (
        f", {len(safety_rules.placeholders)} placeholder thresholds"
        if safety_rules.placeholders
        else ""
    )
    meta = (
        f"Data from {_day(start)} to {_day(as_of)} ({history} days) &middot; rules version "
        f"{rules.version} &middot; safety rules version {safety_rules.version}"
        f"{_e(placeholders)}"
    )
    synthetic = (
        " The data is synthetic; the grey bars under the charts show the scenarios it was "
        "generated with."
        if truth is not None
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="bodybaseline">
<meta name="bodybaseline-person" content="{_e(advice.person_id)}">
<meta name="bodybaseline-data-from" content="{start.isoformat()}">
<title>{_e(title)}: bodybaseline</title>
<style>{STYLE}</style>
</head>
<body>
<div class="viz-root">
<main>
<div class="eyebrow">bodybaseline &middot; what the engine decided</div>
<h1>{_e(title)}</h1>
<p class="meta">{meta}</p>
<p class="notice"><strong>Not a medical device.</strong> Findings describe changes against this
person's own usual range. They do not diagnose and are not medical advice. Only data up to
{_e(_day(as_of))} is used.{_e(synthetic)}</p>

{decision}

<section>
<h2>What the person would see</h2>
<p class="lead">The plain text a product would show, with the findings each sentence relies
on. The product decides how it looks.</p>
{_message(advice, numbers)}
</section>

<section>
<h2>Why: the findings behind it</h2>
<p class="lead">Lasting changes against the person's usual range in the last {lookback} days,
each with every data point behind it.</p>
{flags}{cards}
</section>

<section>
<h2>The data the engine had</h2>
<p class="lead">The last {shown_days} days up to {_e(_day(as_of))}. Hover a chart, or focus it
and use the arrow keys, to read each day.</p>
{_legend(truth is not None)}
{"".join(charts)}
</section>

<section>
<h2>What the app receives</h2>
<p class="lead">The same decision as data, from <code>Advice.as_dict()</code> or
<code>bodybaseline advise --json</code>.</p>
<div class="card"><details><summary>JSON ({len(payload.splitlines())} lines)</summary>
<pre>{_e(payload)}</pre></details></div>
</section>

<footer>Made with bodybaseline. The usual level is the median of the 28 days before each day;
the shaded range is {BAND_WIDTH:g} spreads either side. A device change starts a new baseline,
and a time-zone change leaves a few days out. Every value is in the table views.</footer>
</main>
</div>
<script>{SCRIPT}</script>
</body>
</html>
"""
