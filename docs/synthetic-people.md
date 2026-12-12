# Synthetic people

Every measurement in this project is made on people produced by `bodybaseline/synth.py`. Because each person's scenarios are written down before any detector sees the data, detections, false alarms and delays can be counted exactly.

> The numbers on this page are **assumptions of the generator**, chosen to be plausible for testing a detector. They are not clinical reference values, and results measured on these people say how the code behaves on this generator, not how it behaves on real bodies.

## A person

| | resting heart rate | HRV (RMSSD) | sleep duration | steps |
|---|---|---|---|---|
| usual level | normal(61, 7) bpm, kept in 44–85 | log-normal, median 42 ms, kept in 12–150 | normal(425, 30) min, kept in 340–510 | log-normal, median 7,500, kept in 2,500–20,000 |
| day-to-day spread | 1.5–3.0 bpm | 10–20 % | 25–50 min | 20–35 % |
| carry-over to the next day | 0.4 | 0.3 | 0.2 | 0.1 |
| weekend shift | 0 to +1.5 bpm | 0 to −6 % | +10 to +50 min | −30 % to +20 % |
| drift over the whole period | normal(0, 1.5) bpm | normal(0, 5 %) | normal(0, 10) min | normal(0, 8 %) |

- HRV and steps are generated on a log scale, so their noise and effects are relative.
- The noise is autoregressive: a bad night pulls the next one a little, as in real data.
- About 5 % of nights have no sleep, resting heart rate or HRV (watch not worn at night) and about 3 % of days have no steps.
- About 0.4 % of heart-rate and HRV values are 0, the off-wrist reading some devices report. They are marked implausible and left out of baselines.
- Each person lives in one home time zone and starts on one device.
- `--same-levels` gives everyone the centre of the usual-level row (61 bpm, 42 ms, 425 min, 7,500 steps) and leaves everything else as the seed draws it. It is a control: it shows how much a result owes to people differing in their usual levels.

## Scenarios

No scenario starts in the first 42 days, so a baseline can form, and two scenarios are always at least 14 quiet days apart. A person gets zero to three scenarios (weights 25, 35, 25 and 15 %). The effects ramp up over two days.

| kind | expected | length | effect at full strength |
|---|---|---|---|
| `sleep_debt` | yes | 10–16 days | sleep −70 to −110 min, HRV −3 to −8 %, resting heart rate +0.5 to +2 bpm |
| `training_overload` | yes | 7–14 days | resting heart rate +4 to +8 bpm, HRV −15 to −30 %, steps +20 to +50 % |
| `illness_onset` | yes | 4–9 days | resting heart rate +5 to +10 bpm, HRV −20 to −40 %, sleep +20 to +60 min, steps −40 to −70 % |
| `travel` | no | 5–12 days away, plus 2 days | time zone 5 hours or more away; for 3 days after each flight, sleep −40 to −90 min and resting heart rate +1 to +4 bpm (fading); steps +10 to +40 % while away |
| `device_swap` | no | permanent; scored for 28 days | a new device from the start day, with an offset: HRV ±12 to 30 %, resting heart rate ∓1.5 to 3 bpm, sleep +15 to +35 min, steps ±15 % |
| `data_gap` | no | 4–12 days | no data at all |

"Expected" means a real change in the body that a finding should report. The other three are artefacts: a finding during them is a false alarm. A good detector does not confuse travel with illness, or a new watch with a change in the person.

The truth file records each scenario with its start, end, effects and details (the destination time zone, the new device), so any result can be traced back to the person and the days behind it.

## Commands

```bash
bodybaseline synth --people 200 --days 180 --seed 7 --out data/synthetic/cohort
bodybaseline synth --people 1 --scenario illness_onset --scenario device_swap --out data/synthetic/demo
```

The same seed always produces the same people. `data/` is ignored by git; the files are regenerated from the command.
