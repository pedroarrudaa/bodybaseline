# Changelog

Notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Calls to Claude through the API or the Claude Code CLI, with record and replay for offline tests and demos.
- Daily metrics model (sleep duration, resting heart rate, HRV as RMSSD, steps) with source, device and time zone; CSV and JSON reading and writing that keeps missing days missing and checks units. `bodybaseline check` summarises a file.
- Seeded synthetic people with their own levels, weekly rhythm, carried-over noise, drift and missing nights, and six scenarios with known start and end (sleep debt, training overload, illness onset, travel, device swap, data gap). `bodybaseline synth` writes the data and the truth side by side.
- Personal baselines: median and median absolute deviation over the 28 days before each day, a log scale for HRV and steps, a spread floor, 14 days of warm-up, a new baseline on a new device, and a washout after a time-zone change. Thresholds are read from `bodybaseline/rules/default.toml`. `bodybaseline baseline` shows one person day by day.
- Findings: lasting deviations in the direction that matters, with a persistence rule that tolerates a missing day, and patterns across metrics (`recovery_strain`). Each finding carries its start, end, confirmation day, strength and every data point behind it. Thresholds live in the rules file. `bodybaseline findings` prints them or writes JSON.
- Detection eval: three methods on the same people and rules (personal, personal without artefact handling, population reference), with detection per scenario and its 95 % Wilson interval, median delay, false alarms per person-month and artefacts that raised a finding. `bodybaseline eval` writes the report with its date, command, data and machine.
- Rules can average a metric's score over several days (`average_days`), for changes that accumulate such as sleep debt.
- `bodybaseline report` writes one person's report as a self-contained HTML page. It shows the findings with their evidence, then each metric against the usual range with finding periods, device and time-zone changes, a hover readout, a table view and dark mode.
- Safety rules in their own file, meant for a health professional: red flags that always produce a fixed escalation message, and forbidden-content patterns (diagnosis, medication, dosage, false reassurance). Every clinical threshold ships as a placeholder and the tool says so. `bodybaseline safety` shows the rules and checks sentences; `findings` and `report` list red flags.
- A `very_high_resting_heart_rate` scenario, generated only when asked for by name, to test escalation.

### Changed

- Rules version 2, tuned on the development cohort (seed 1): sleep uses the mean score of 7 nights (threshold 1.25, 3 days), and a resting-heart-rate finding needs 4 days instead of 3.
