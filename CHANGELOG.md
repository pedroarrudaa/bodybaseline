# Changelog

Notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Calls to Claude through the API or the Claude Code CLI, with record and replay for offline tests and demos.
- Daily metrics model (sleep duration, resting heart rate, HRV as RMSSD, steps) with source, device and time zone; CSV and JSON reading and writing that keeps missing days missing and checks units. `bodybaseline check` summarises a file.
- Seeded synthetic people with their own levels, weekly rhythm, carried-over noise, drift and missing nights, and six scenarios with known start and end (sleep debt, training overload, illness onset, travel, device swap, data gap). `bodybaseline synth` writes the data and the truth side by side.
- Personal baselines: median and median absolute deviation over the 28 days before each day, a log scale for HRV and steps, a spread floor, 14 days of warm-up, a new baseline on a new device, and a washout after a time-zone change. Thresholds are read from `bodybaseline/rules/default.toml`. `bodybaseline baseline` shows one person day by day.
- Findings: lasting deviations in the direction that matters, with a persistence rule that tolerates a missing day, and patterns across metrics (`recovery_strain`). Each finding carries its start, end, confirmation day, strength and every data point behind it. Thresholds live in the rules file. `bodybaseline findings` prints them or writes JSON.
