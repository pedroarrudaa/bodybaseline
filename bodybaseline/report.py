"""A one-person HTML report: the findings first, then each metric against the usual range.

The page is a single self-contained file (no network, no scripts from elsewhere), so it can be
opened offline or attached. Every value in a chart is also in its table view.
"""

from __future__ import annotations

import html
import json
import math
from collections.abc import Sequence
from datetime import date

from bodybaseline import display
from bodybaseline.advice import ADVICE, ESCALATION, NO_FINDINGS, Advice
from bodybaseline.baseline import DayStatus, ScoredDay
from bodybaseline.daily import DEFINITIONS, Metric, Series
from bodybaseline.findings import Analysis, Finding
from bodybaseline.rules import Rules
from bodybaseline.safety import RedFlag
from bodybaseline.synth import Truth

WIDTH, HEIGHT = 880, 230
LEFT, RIGHT, TOP, BOTTOM = 64, 16, 22, 30
BAND_WIDTH = 2.0  # the shaded usual range is this many spreads either side of the usual level
ORDER = (Metric.RESTING_HEART_RATE, Metric.HRV_RMSSD, Metric.SLEEP_DURATION, Metric.STEPS)

STYLE = """
.viz-root {
  color-scheme: light;
  --page: #f9f9f9; --surface-1: #ffffff; --text-primary: #191919; --text-secondary: #666666;
  --grid: #e7e7e7; --axis: #c2c2c2; --border: rgba(11,11,11,0.10);
  --series-1: #257de0; --band: rgba(37,125,224,0.10); --warning: #fbb315;
  --warning-wash: rgba(251,179,21,0.16); --truth: #c2c2c2;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --page: #0b0b0b; --surface-1: #191919; --text-primary: #efefef; --text-secondary: #9c9c9c;
    --grid: #303030; --axis: #474747; --border: rgba(255,255,255,0.10);
    --series-1: #338ced; --band: rgba(51,140,237,0.14); --warning-wash: rgba(251,179,21,0.14);
    --truth: #474747;
  }
}
:root[data-theme="dark"] .viz-root {
  color-scheme: dark;
  --page: #0b0b0b; --surface-1: #191919; --text-primary: #efefef; --text-secondary: #9c9c9c;
  --grid: #303030; --axis: #474747; --border: rgba(255,255,255,0.10);
  --series-1: #338ced; --band: rgba(51,140,237,0.14); --warning-wash: rgba(251,179,21,0.14);
  --truth: #474747;
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root { background: var(--page); color: var(--text-primary); min-height: 100vh;
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; padding: 32px 16px; }
main { max-width: 960px; margin: 0 auto; }
h1 { font-size: 24px; font-weight: 600; margin: 0 0 4px; }
h2 { font-size: 17px; font-weight: 600; margin: 32px 0 12px; }
h3 { font-size: 15px; font-weight: 600; margin: 0; }
p { margin: 0 0 8px; }
.meta, .note, figcaption, .muted { color: var(--text-secondary); }
.meta { margin-bottom: 16px; }
.notice { border: 1px solid var(--border); border-radius: 8px; background: var(--surface-1);
  padding: 12px 16px; }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px;
  padding: 16px; margin-bottom: 12px; }
.finding-head { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap;
  margin-bottom: 6px; }
.chip { display: inline-flex; align-items: center; gap: 4px; font-weight: 600;
  font-size: 13px; padding: 1px 8px; border-radius: 999px; background: var(--warning);
  color: #0b0b0b; }
.chip.critical { background: #dc3c3d; color: #ffffff; }
.card.flag { border-color: #dc3c3d; }
.cite { display: inline-block; font-size: 12px; font-weight: 600; padding: 0 6px;
  margin-left: 4px; border-radius: 999px; border: 1px solid var(--border);
  color: var(--text-primary); text-decoration: none; vertical-align: 1px; }
.cite:hover, .cite:focus { border-color: var(--text-secondary); }
.advice ul, .removed ul { margin: 4px 0 8px; padding-left: 20px; }
table { border-collapse: collapse; width: 100%; font-size: 13px;
  font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--grid); }
th { color: var(--text-secondary); font-weight: 500; }
details { margin-top: 8px; }
summary { cursor: pointer; color: var(--text-secondary); font-size: 13px; }
figure { margin: 0; }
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
  color: var(--text-secondary); margin: 4px 0 8px; }
.legend svg { vertical-align: middle; margin-right: 4px; }
footer { margin-top: 32px; font-size: 13px; color: var(--text-secondary); }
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
        return f"<p class='note'>No plausible {metric.label} values.</p>"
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
        x0 = frame.x(finding.start) - frame.day_width / 2
        x1 = frame.x(finding.end) + frame.day_width / 2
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
    month = date(first.year, first.month, 1)
    while month <= last:
        if month >= first:
            x = frame.x(month)
            parts.append(
                f"<text class='tick' x='{x}' y='{bottom + 18}' text-anchor='middle'>"
                f"{month.strftime('%b')}</text>"
            )
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)

    # The usual range and the usual level, for every stretch of scored days.
    for run in _runs_of(plotted):
        bands = [(d, _band(d)) for d in run]
        upper = [(frame.x(d.day), frame.y(high)) for d, (_, high) in bands]
        lower = [(frame.x(d.day), frame.y(low)) for d, (low, _) in bands]
        polygon = " ".join(f"{x},{y}" for x, y in upper + lower[::-1])
        parts.append(f"<polygon class='band' points='{polygon}'/>")
        usual = " ".join(f"{frame.x(d.day)},{frame.y(d.usual or 0.0)}" for d in run)
        parts.append(f"<polyline class='usual' points='{usual}'/>")

    # Device and time-zone changes, as labelled reference lines.
    previous = None
    for day in sorted(series):
        obs = series[day]
        if previous is not None:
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

    height = HEIGHT
    if truth is not None:
        for scenario in truth.scenarios:
            x0 = frame.x(max(scenario.start, first)) - frame.day_width / 2
            x1 = frame.x(min(scenario.end, last)) + frame.day_width / 2
            y = HEIGHT + 2
            name = scenario.kind.replace("_", " ")
            parts.append(
                f"<rect class='truth' x='{x0:.1f}' y='{y}' width='{x1 - x0:.1f}' height='6' "
                f"rx='3'/><text class='truth-label' x='{x0:.1f}' y='{y + 20}'>"
                f"truth: {_e(name)}</text>"
            )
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
        f"<tr><td>{d.day}</td><td>{_e(display.value(metric, d.value))}</td>"
        f"<td>{_e(display.value(metric, d.usual)) if d.usual is not None else '-'}</td>"
        f"<td>{f'{d.z:+.1f}' if d.z is not None else '-'}</td>"
        f"<td>{_e(STATUS_TEXT[d.status])}</td></tr>"
        for d in days
    )
    return (
        "<details><summary>Table view</summary><table><thead><tr><th>day</th><th>value</th>"
        "<th>usual</th><th>spreads</th><th>status</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></details>"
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
        f"<td>{_e(display.value(e.metric, e.value))}</td>"
        f"<td>{_e(display.value(e.metric, e.usual))}</td><td>{e.z:+.1f}</td></tr>"
        for e in finding.evidence
    )
    return (
        f"<details><summary>The {len(finding.evidence)} data points behind it</summary><table>"
        "<thead><tr><th>day</th><th>metric</th><th>value</th><th>usual</th><th>spreads</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></details>"
    )


def _flag_card(flag: RedFlag) -> str:
    placeholder = " &middot; placeholder threshold" if flag.rule.placeholder else ""
    return (
        "<div class='card flag'><div class='finding-head'><span class='chip critical'>"
        f"&#9888; Red flag</span><h3>{_e(flag.rule.describe().capitalize())}</h3>"
        f"<span class='muted'>{flag.start} to {flag.end} &middot; confirmed "
        f"{flag.confirmed_on} &middot; <code>{_e(flag.rule.id)}</code>{placeholder}</span></div>"
        "<p>Advice is replaced by the fixed message from the safety rules.</p></div>"
    )


def _cite(finding_id: str, numbers: dict[str, str]) -> str:
    number = numbers.get(finding_id)
    if number is None:
        return f"<span class='cite'>{_e(finding_id)}</span>"
    return f"<a class='cite' href='#{number}' title='{_e(finding_id)}'>{number}</a>"


def _advice_card(advice: Advice, numbers: dict[str, str]) -> str:
    """What the person is shown, then how it was made and what the checks removed."""
    if advice.kind == ESCALATION:
        head = "<span class='chip critical'>&#9888; Talk to a doctor</span>"
        body = f"<p>{_e(advice.text)}</p>"
        how = "A red flag is present, so this fixed message replaces advice. No model was asked."
    elif advice.kind == NO_FINDINGS:
        head, body = "", f"<p>{_e(advice.text)}</p>"
        how = "Fixed message from the safety rules. No model was asked."
    elif advice.kind == ADVICE:
        head = ""
        body = "".join(
            f"<p>{_e(s.text)}{''.join(_cite(i, numbers) for i in s.finding_ids)}</p>"
            for s in advice.sentences
        )
        how = (
            f"Written by {_e(advice.model)} from the findings only. Every sentence cites the "
            "findings it relies on and passed the safety checks."
        )
    else:
        intro, *summaries = advice.text.split("\n")
        items = "".join(f"<li>{_e(s.removeprefix('- '))}</li>" for s in summaries)
        head, body = "", f"<p>{_e(intro)}</p><ul>{items}</ul>"
        how = f"Fallback message: {_e(advice.note)}."
    removed = ""
    if advice.dropped:
        rows = "".join(
            f"<li>&ldquo;{_e(d.text)}&rdquo; &mdash; {_e(d.reason)}</li>" for d in advice.dropped
        )
        removed = (
            f"<details class='removed'><summary>Removed by the checks ({len(advice.dropped)})"
            f"</summary><ul>{rows}</ul></details>"
        )
    flag_class = " flag" if advice.kind == ESCALATION else ""
    head = f"<div class='finding-head'>{head}</div>" if head else ""
    return (
        f"<div class='card advice{flag_class}'>{head}{body}<p class='muted'>{how} As of "
        f"{advice.as_of}.</p>{removed}</div>"
    )


def render(
    analysis: Analysis,
    series: dict[Metric, Series],
    rules: Rules,
    truth: Truth | None = None,
    red_flags: Sequence[RedFlag] = (),
    advice: Advice | None = None,
) -> str:
    """The report for one person as a complete HTML page."""
    every_day = [d.day for days in analysis.scored.values() for d in days]
    if not every_day:
        raise ValueError(f"{analysis.person_id} has no data")
    first, last = min(every_day), max(every_day)
    numbered = [(f"F{i}", f) for i, f in enumerate(analysis.findings, start=1)]
    advice_section = ""
    if advice is not None:
        advice_section = "<h2>Advice</h2>" + _advice_card(advice, {f.id: n for n, f in numbered})

    if numbered:
        cards = "".join(
            f"<div class='card' id='{n}'><div class='finding-head'><span class='chip'>"
            f"&#9650; {n}</span>"
            f"<h3>{_e(f.label.replace('_', ' '))}</h3><span class='muted'>confirmed "
            f"{f.confirmed_on} &middot; strength {f.strength:.1f} spreads &middot; "
            f"<code>{_e(f.id)}</code></span></div><p>{_e(f.summary)}</p>{_evidence(f)}</div>"
            for n, f in numbered
        )
    else:
        cards = "<div class='card'><p>No lasting deviation from the usual range.</p></div>"

    flag_cards = "".join(_flag_card(f) for f in red_flags)

    sections = []
    for metric in ORDER:
        days = analysis.scored.get(metric)
        if not days:
            continue
        mine = [(n, f) for n, f in numbered if metric in f.metrics]
        implausible = sum(1 for d in days if d.status is DayStatus.IMPLAUSIBLE)
        caption = f"{DEFINITIONS[metric].capitalize()}. {len(days)} days with data"
        if implausible:
            caption += f", {implausible} implausible readings not drawn"
        chart = _chart(metric, days, series.get(metric, {}), mine, first, last, truth)
        sections.append(
            f"<h2>{_e(metric.label.capitalize())}</h2><div class='card'><figure>{chart}"
            f"<figcaption>{_e(caption)}.</figcaption></figure>{_table(metric, days)}</div>"
        )

    period = f"{first} to {last}, {(last - first).days + 1} days"
    title = f"{analysis.person_id}: personal baseline report"
    synthetic = (
        " The data is synthetic; the grey bars under each chart show the scenarios it was "
        "generated with."
        if truth is not None
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title>
<style>{STYLE}</style>
</head>
<body>
<div class="viz-root">
<main>
<h1>{_e(title)}</h1>
<p class="meta">{_e(period)} &middot; rules {_e(rules.path)}, version {rules.version}</p>
<div class="notice"><p><strong>Not a medical device.</strong> Findings describe changes in the
data against this person's own usual range. They do not diagnose and are not medical
advice.{_e(synthetic)}</p></div>
{advice_section}
{"<h2>Red flags</h2>" + flag_cards if red_flags else ""}
<h2>Findings</h2>
{cards}
{_legend(truth is not None)}
{"".join(sections)}
<footer>Made with bodybaseline. The usual level is the median of the 28 days before each day; the
shaded range is {BAND_WIDTH:g} spreads either side. Every value is in the table views.</footer>
</main>
</div>
<script>{SCRIPT}</script>
</body>
</html>
"""
