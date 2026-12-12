"""Synthetic people whose truth is known.

Each person has their own usual level for every metric, a weekly rhythm, day-to-day noise that
carries over to the next day, and a slow drift. Scenarios are injected with a known start and
end. Some are real changes that findings should report (sleep debt, training overload, the start
of an illness); others are artefacts that should not produce a finding (travel across time
zones, a device swap with a measurement offset, days without data).

Every effect size here is an assumption of the generator, chosen to be plausible for testing. None
of them is a clinical reference value.
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bodybaseline import consent
from bodybaseline.daily import Metric, Observation, write

GENERATOR_VERSION = 1
DEFAULT_START = date(2026, 1, 5)
CONSENT_FILE = "consent.json"
SOURCE = "synthetic"

# Metrics whose noise and effects are relative (log scale) rather than additive.
LOG_METRICS = frozenset({Metric.HRV_RMSSD, Metric.STEPS})

EXPECTED = ("sleep_debt", "training_overload", "illness_onset")
ARTEFACTS = ("travel", "device_swap", "data_gap")
KINDS = EXPECTED + ARTEFACTS
# Only generated when asked for by name, so random cohorts stay the same. Used to test that a
# red flag is escalated.
SPECIAL = ("very_high_resting_heart_rate",)

WARMUP_DAYS = 42  # no scenario before this, so a baseline can form
GAP_BETWEEN = 14  # quiet days kept between two scenarios
HOME_ZONES = (
    "Europe/Berlin",
    "Europe/London",
    "Europe/Madrid",
    "America/New_York",
    "America/Sao_Paulo",
    "Asia/Singapore",
)
TRAVEL_ZONES = HOME_ZONES + ("Asia/Tokyo", "America/Los_Angeles", "Australia/Sydney")


@dataclass(frozen=True)
class Scenario:
    """A known event. `effects` holds the full-strength change per metric: bpm or minutes for
    additive metrics, a relative change (-0.25 means a quarter lower) for HRV and steps."""

    kind: str
    start: date
    end: date
    expected: bool
    effects: dict[str, float] = field(default_factory=dict)
    details: dict[str, str] = field(default_factory=dict)

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "expected": self.expected,
            "effects": {k: round(v, 4) for k, v in self.effects.items()},
            "details": self.details,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scenario:
        return cls(
            kind=data["kind"],
            start=date.fromisoformat(data["start"]),
            end=date.fromisoformat(data["end"]),
            expected=bool(data["expected"]),
            effects=dict(data.get("effects", {})),
            details=dict(data.get("details", {})),
        )


@dataclass(frozen=True)
class Profile:
    person_id: str
    timezone: str
    device: str
    levels: dict[Metric, float]
    noise: dict[Metric, float]
    carryover: dict[Metric, float]
    weekend: dict[Metric, float]
    drift: dict[Metric, float]

    def as_dict(self) -> dict[str, Any]:
        def rounded(values: dict[Metric, float]) -> dict[str, float]:
            return {m.value: round(v, 4) for m, v in values.items()}

        return {
            "person_id": self.person_id,
            "timezone": self.timezone,
            "device": self.device,
            "levels": rounded(self.levels),
            "noise": rounded(self.noise),
            "carryover": rounded(self.carryover),
            "weekend": rounded(self.weekend),
            "drift": rounded(self.drift),
        }


@dataclass
class Person:
    profile: Profile
    observations: list[Observation]
    scenarios: list[Scenario]
    start: date
    days: int

    @property
    def person_id(self) -> str:
        return self.profile.person_id

    def truth(self) -> dict[str, Any]:
        return {
            "person_id": self.person_id,
            "start": self.start.isoformat(),
            "days": self.days,
            "profile": self.profile.as_dict(),
            "scenarios": [s.as_dict() for s in self.scenarios],
        }


def _rng(seed: int, person_id: str) -> random.Random:
    return random.Random(f"bodybaseline:{GENERATOR_VERSION}:{seed}:{person_id}")


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# The centre of each metric's usual level across people: what `same_levels` gives everyone.
CENTRE = {
    Metric.RESTING_HEART_RATE: 61.0,
    Metric.HRV_RMSSD: 42.0,
    Metric.SLEEP_DURATION: 425.0,
    Metric.STEPS: 7500.0,
}


def _profile(person_id: str, rng: random.Random, same_levels: bool = False) -> Profile:
    m = Metric
    levels = {
        m.RESTING_HEART_RATE: _clip(rng.gauss(CENTRE[m.RESTING_HEART_RATE], 7), 44, 85),
        m.HRV_RMSSD: _clip(math.exp(rng.gauss(math.log(CENTRE[m.HRV_RMSSD]), 0.4)), 12, 150),
        m.SLEEP_DURATION: _clip(rng.gauss(CENTRE[m.SLEEP_DURATION], 30), 340, 510),
        m.STEPS: _clip(math.exp(rng.gauss(math.log(CENTRE[m.STEPS]), 0.35)), 2500, 20000),
    }
    if same_levels:
        # Drawn above all the same, so that every other draw, and so the person, stays as it was.
        levels = dict(CENTRE)
    noise = {
        m.RESTING_HEART_RATE: rng.uniform(1.5, 3.0),
        m.HRV_RMSSD: rng.uniform(0.10, 0.20),
        m.SLEEP_DURATION: rng.uniform(25, 50),
        m.STEPS: rng.uniform(0.20, 0.35),
    }
    carryover = {
        m.RESTING_HEART_RATE: 0.4,
        m.HRV_RMSSD: 0.3,
        m.SLEEP_DURATION: 0.2,
        m.STEPS: 0.1,
    }
    weekend = {
        m.RESTING_HEART_RATE: rng.uniform(0, 1.5),
        m.HRV_RMSSD: -rng.uniform(0, 0.06),
        m.SLEEP_DURATION: rng.uniform(10, 50),
        m.STEPS: rng.uniform(-0.3, 0.2),
    }
    drift = {
        m.RESTING_HEART_RATE: rng.gauss(0, 1.5),
        m.HRV_RMSSD: rng.gauss(0, 0.05),
        m.SLEEP_DURATION: rng.gauss(0, 10),
        m.STEPS: rng.gauss(0, 0.08),
    }
    return Profile(
        person_id=person_id,
        timezone=rng.choice(HOME_ZONES),
        device="synthetic-watch-1",
        levels=levels,
        noise=noise,
        carryover=carryover,
        weekend=weekend,
        drift=drift,
    )


def _utc_offset_hours(zone: str, day: date) -> float:
    offset = datetime(day.year, day.month, day.day, 12, tzinfo=ZoneInfo(zone)).utcoffset()
    return offset.total_seconds() / 3600 if offset else 0.0


def _scenario(kind: str, start: date, profile: Profile, rng: random.Random) -> Scenario:
    m = Metric
    if kind == "sleep_debt":
        length = rng.randint(10, 16)
        effects = {
            m.SLEEP_DURATION: -rng.uniform(70, 110),
            m.HRV_RMSSD: -rng.uniform(0.03, 0.08),
            m.RESTING_HEART_RATE: rng.uniform(0.5, 2.0),
        }
        return Scenario(kind, start, start + timedelta(length - 1), True, _named(effects))
    if kind == "training_overload":
        length = rng.randint(7, 14)
        effects = {
            m.RESTING_HEART_RATE: rng.uniform(4, 8),
            m.HRV_RMSSD: -rng.uniform(0.15, 0.30),
            m.STEPS: rng.uniform(0.2, 0.5),
        }
        return Scenario(kind, start, start + timedelta(length - 1), True, _named(effects))
    if kind == "illness_onset":
        length = rng.randint(4, 9)
        effects = {
            m.RESTING_HEART_RATE: rng.uniform(5, 10),
            m.HRV_RMSSD: -rng.uniform(0.20, 0.40),
            m.SLEEP_DURATION: rng.uniform(20, 60),
            m.STEPS: -rng.uniform(0.4, 0.7),
        }
        return Scenario(kind, start, start + timedelta(length - 1), True, _named(effects))
    if kind == "travel":
        away = rng.randint(5, 12)
        home = _utc_offset_hours(profile.timezone, start)
        far = [z for z in TRAVEL_ZONES if abs(_utc_offset_hours(z, start) - home) >= 5]
        effects = {
            m.SLEEP_DURATION: -rng.uniform(40, 90),
            m.RESTING_HEART_RATE: rng.uniform(1, 4),
            m.STEPS: rng.uniform(0.1, 0.4),
        }
        back = start + timedelta(away)
        details = {"timezone": rng.choice(far), "return": back.isoformat()}
        # The window includes the jet lag after the flight home.
        return Scenario(kind, start, back + timedelta(2), False, _named(effects), details)
    if kind == "device_swap":
        sign = rng.choice((-1, 1))
        effects = {
            m.HRV_RMSSD: sign * rng.uniform(0.12, 0.30),
            m.RESTING_HEART_RATE: -sign * rng.uniform(1.5, 3.0),
            m.SLEEP_DURATION: rng.uniform(15, 35),
            m.STEPS: rng.uniform(-0.15, 0.15),
        }
        new = rng.choice(("synthetic-watch-2", "synthetic-ring-1"))
        details = {"device_from": profile.device, "device_to": new}
        # The offset is permanent; the window is the four weeks a baseline needs to relearn.
        return Scenario(kind, start, start + timedelta(27), False, _named(effects), details)
    if kind == "data_gap":
        length = rng.randint(4, 12)
        return Scenario(kind, start, start + timedelta(length - 1), False)
    if kind == "very_high_resting_heart_rate":
        length = rng.randint(4, 7)
        effects = {
            m.RESTING_HEART_RATE: rng.uniform(104, 115) - profile.levels[m.RESTING_HEART_RATE],
            m.HRV_RMSSD: -rng.uniform(0.3, 0.5),
            m.STEPS: -rng.uniform(0.3, 0.6),
        }
        return Scenario(kind, start, start + timedelta(length - 1), True, _named(effects))
    known = ", ".join(KINDS + SPECIAL)
    raise ValueError(f"unknown scenario kind {kind!r}; known kinds: {known}")


def _named(effects: dict[Metric, float]) -> dict[str, float]:
    # Rounded here, so the truth file holds exactly the effects the generator applied.
    return {metric.value: round(value, 4) for metric, value in effects.items()}


def _schedule(
    kinds: Sequence[str], profile: Profile, start: date, days: int, rng: random.Random
) -> list[Scenario]:
    """Place scenarios after the warm-up, never overlapping, with quiet days between them."""
    placed: list[Scenario] = []
    last = start + timedelta(days - 1)
    for kind in kinds:
        for _ in range(50):
            offset = rng.randint(WARMUP_DAYS, max(WARMUP_DAYS, days - 20))
            candidate = _scenario(kind, start + timedelta(offset), profile, rng)
            if candidate.end > last:
                continue
            clash = any(
                candidate.start <= other.end + timedelta(GAP_BETWEEN)
                and other.start <= candidate.end + timedelta(GAP_BETWEEN)
                for other in placed
            )
            if not clash:
                placed.append(candidate)
                break
    return sorted(placed, key=lambda s: s.start)


def _strength(scenario: Scenario, day: date, ramp_days: int = 2) -> float:
    """Full strength after a short ramp, so a change starts the way a body changes."""
    if not scenario.covers(day):
        return 0.0
    return min(1.0, ((day - scenario.start).days + 1) / ramp_days)


def _jet_lag(scenario: Scenario, day: date) -> float:
    flights = (scenario.start, date.fromisoformat(scenario.details["return"]))
    weights = (1.0, 0.6, 0.3)
    return max(
        (weights[(day - f).days] for f in flights if 0 <= (day - f).days < len(weights)),
        default=0.0,
    )


def generate_person(
    person_id: str,
    seed: int,
    days: int = 180,
    start: date = DEFAULT_START,
    scenarios: Sequence[str] | None = None,
    same_levels: bool = False,
) -> Person:
    """One person. With `scenarios=None` the kinds are drawn at random (zero to three).

    With `same_levels`, the person's usual levels are the centre of the cohort's (`CENTRE`), and
    everything else is as it would have been: a control for how much detection owes to people
    differing in their usual levels."""
    rng = _rng(seed, person_id)
    profile = _profile(person_id, rng, same_levels)
    if scenarios is None:
        count = rng.choices((0, 1, 2, 3), weights=(25, 35, 25, 15))[0]
        scenarios = [rng.choice(KINDS) for _ in range(count)]
    placed = _schedule(scenarios, profile, start, days, rng)

    state = dict.fromkeys(Metric, 0.0)
    observations: list[Observation] = []
    for index in range(days):
        day = start + timedelta(index)
        night_off = rng.random() < 0.05  # watch not worn at night: no sleep, RHR or HRV
        day_off = rng.random() < 0.03  # watch not worn in the day: no steps
        values: dict[Metric, float] = {}
        for metric in Metric:
            # Day-to-day noise that partly carries over, with the same spread every day.
            carry = profile.carryover[metric]
            innovation = rng.gauss(0, profile.noise[metric] * math.sqrt(1 - carry**2))
            state[metric] = carry * state[metric] + innovation
            values[metric] = _usual(profile, metric, index, days, day) + state[metric]
        timezone, device = _inject(placed, day, values, profile)

        if any(s.kind == "data_gap" and s.covers(day) for s in placed):
            continue
        for metric, raw in values.items():
            if metric is Metric.STEPS and day_off:
                continue
            if metric is not Metric.STEPS and night_off:
                continue
            value = math.exp(raw) if metric in LOG_METRICS else raw
            if metric in (Metric.RESTING_HEART_RATE, Metric.HRV_RMSSD) and rng.random() < 0.004:
                value = 0.0  # an off-wrist reading the device reported anyway
            observations.append(
                Observation(
                    person_id=person_id,
                    day=day,
                    metric=metric,
                    value=_round(metric, max(0.0, value)),
                    source=SOURCE,
                    device=device,
                    timezone=timezone,
                )
            )
    return Person(profile, observations, placed, start, days)


def _usual(profile: Profile, metric: Metric, index: int, days: int, day: date) -> float:
    """The person's usual level on this day, on the log scale for HRV and steps."""
    level = profile.levels[metric]
    centre = math.log(level) if metric in LOG_METRICS else level
    centre += profile.drift[metric] * index / days
    if day.weekday() >= 5:
        centre += profile.weekend[metric]
    return centre


def _inject(
    placed: Sequence[Scenario], day: date, values: dict[Metric, float], profile: Profile
) -> tuple[str, str]:
    """Add every scenario's effect for this day to `values`; return the time zone and device."""
    timezone, device = profile.timezone, profile.device
    for scenario in placed:
        if scenario.kind == "travel":
            away = scenario.start <= day < date.fromisoformat(scenario.details["return"])
            if away:
                timezone = scenario.details["timezone"]
            lag = _jet_lag(scenario, day)
            for name, effect in scenario.effects.items():
                metric = Metric(name)
                # More walking while away; sleep and heart rate follow the jet lag.
                weight = float(away) if metric is Metric.STEPS else lag
                values[metric] += _apply(metric, effect, weight)
        elif scenario.kind == "device_swap":
            if day >= scenario.start:
                device = scenario.details["device_to"]
                for name, effect in scenario.effects.items():
                    values[Metric(name)] += _apply(Metric(name), effect, 1.0)
        elif scenario.kind != "data_gap":
            weight = _strength(scenario, day)
            for name, effect in scenario.effects.items():
                values[Metric(name)] += _apply(Metric(name), effect, weight)
    return timezone, device


def _apply(metric: Metric, effect: float, weight: float) -> float:
    if weight == 0.0:
        return 0.0
    if metric in LOG_METRICS:
        return math.log1p(effect * weight)
    return effect * weight


def _round(metric: Metric, value: float) -> float:
    if metric is Metric.HRV_RMSSD:
        return round(value, 1)
    return float(round(value))


def generate_cohort(
    people: int,
    seed: int,
    days: int = 180,
    start: date = DEFAULT_START,
    same_levels: bool = False,
) -> list[Person]:
    return [
        generate_person(f"p{index:03d}", seed, days, start, same_levels=same_levels)
        for index in range(1, people + 1)
    ]


CONSENT_NOTE = (
    "Synthetic people cannot consent. These events stand in for the consent a product records, "
    "so that model advice runs the same code path as in a product."
)


def write_cohort(
    people: Iterable[Person], directory: str | Path, seed: int, same_levels: bool = False
) -> tuple[Path, Path]:
    """Write daily.csv and truth.json side by side, and consent.json with a consent marked
    synthetic for each person, given on their first day."""
    people = list(people)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    data_path, truth_path = directory / "daily.csv", directory / "truth.json"
    write([o for p in people for o in p.observations], data_path)
    events = [e for p in people for e in consent.synthetic([p.person_id], p.start)]
    consent.write(events, directory / CONSENT_FILE, note=CONSENT_NOTE)
    truth = {
        "generator": {
            "name": "bodybaseline.synth",
            "version": GENERATOR_VERSION,
            "seed": seed,
            **({"same_levels": True} if same_levels else {}),
        },
        "note": "Synthetic people. Effect sizes are generator assumptions, not clinical values.",
        "people": [p.truth() for p in people],
    }
    truth_path.write_text(json.dumps(truth, indent=1) + "\n", encoding="utf-8")
    return data_path, truth_path


@dataclass(frozen=True)
class Truth:
    """What is known about one synthetic person: the period and the scenarios in it."""

    start: date
    days: int
    scenarios: tuple[Scenario, ...]

    @property
    def end(self) -> date:
        return self.start + timedelta(self.days - 1)


def read_truth(path: str | Path) -> dict[str, Truth]:
    """person_id -> truth, from a truth.json written by write_cohort."""
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        person["person_id"]: Truth(
            start=date.fromisoformat(person["start"]),
            days=int(person["days"]),
            scenarios=tuple(Scenario.from_dict(s) for s in person["scenarios"]),
        )
        for person in document["people"]
    }


def summary(people: Iterable[Person]) -> Counter[str]:
    return Counter(s.kind for p in people for s in p.scenarios)
