# Detection eval

- Date: 2026-12-11
- Command: `bodybaseline eval data/synthetic/test-same-levels --out docs/results/detection-same-levels-2026-12-11.md --json docs/results/detection-same-levels-2026-12-11.json`
- Data: 200 synthetic people, 180 days each, generator version 1, seed 7, the same usual levels for everyone
- Rules: bodybaseline/rules/default.toml, version 2
- Machine: Apple M4 Pro, macOS-15.7.7-x86_64-i386-64bit, Python 3.12.2
- Grace period after a scenario ends: 3 days

Synthetic people only. The effect sizes are generator assumptions (docs/synthetic-people.md), so these numbers describe the code on this generator, not accuracy on real bodies.

## Detection of expected scenarios

Detected / total = rate (95 % Wilson interval); median delay in days from the scenario's start to the confirmation of the first relevant finding.

| method | sleep_debt | training_overload | illness_onset | median delay (days) |
|---|---|---|---|---|
| personal | 45/52 = 87% (75%–93%) | 30/39 = 77% (62%–87%) | 35/37 = 95% (82%–98%) | 3 |
| personal, no artefact handling | 45/52 = 87% (75%–93%) | 30/39 = 77% (62%–87%) | 35/37 = 95% (82%–98%) | 3 |
| population | 51/52 = 98% (90%–100%) | 32/39 = 82% (67%–91%) | 36/37 = 97% (86%–100%) | 4 |

## False alarms

A false alarm is a finding confirmed outside every expected scenario. The rate is per person per 30 days of monitoring outside expected scenarios.

| method | false alarms | per person-month | travel with a finding | device_swap with a finding | data_gap with a finding | all findings |
|---|---|---|---|---|---|---|
| personal | 121 | 0.11 | 0/64 | 6/49 | 0/40 | 313 |
| personal, no artefact handling | 133 | 0.12 | 3/64 | 13/49 | 0/40 | 324 |
| population | 144 | 0.13 | 6/64 | 16/49 | 2/40 | 365 |

## Negative control: another person's scenarios

The same findings, scored against the scenarios of another person: each person in turn gets those of the person 1, 2, 3, 4, 5 places after them, and the results are pooled. A finding then counts only where it falls by chance inside someone else's scenario, so detection should fall far below the table above.

| method | sleep_debt | training_overload | illness_onset |
|---|---|---|---|
| personal | 15/260 = 6% (4%–9%) | 14/195 = 7% (4%–12%) | 12/185 = 6% (4%–11%) |
| personal, no artefact handling | 14/260 = 5% (3%–9%) | 14/195 = 7% (4%–12%) | 12/185 = 6% (4%–11%) |
| population | 14/260 = 5% (3%–9%) | 19/195 = 10% (6%–15%) | 10/185 = 5% (3%–10%) |

## Methods

- **personal**: own 28-day baseline, device reset and travel washout.
- **personal, no artefact handling**: own 28-day baseline, no device reset, no travel washout.
- **population**: one reference for everyone: the cohort's pooled median and spread.

All three use the same rules file: thresholds, persistence and patterns. Only the reference for "usual" changes.
