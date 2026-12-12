# Roadmap

Goal: from daily wearable data, findings a person can verify and advice that never leaves its safety rules, with detections, false alarms and safety measured on people whose truth is known.

Milestones are done in order, one per change. Each one leaves the toolkit working and the tests green.

- [x] **LLM layer.** Claude through the API or the Claude Code CLI, with record and replay.
- [x] **Daily metrics model.**
  - One record per person, day and metric (sleep duration, resting heart rate, heart-rate variability, steps), with source, device and local time zone.
  - Read and write CSV and JSON. Missing days stay missing; they are never filled with zeros.
- [x] **Synthetic people.**
  - A seeded generator: each person has their own usual levels, a weekly rhythm and day-to-day noise.
  - Scenarios injected with known start and end: accumulated sleep debt, training overload (resting heart rate up, heart-rate variability down), the start of an illness, travel across time zones, a device swap with a measurement offset, runs of missing days.
  - The truth for each person is written next to their data as JSON.
- [x] **Personal baselines.**
  - A rolling, robust estimate of each metric's usual level and spread (median and median absolute deviation), with a minimum history before it is trusted.
  - Days marked as artefacts (gaps, travel, the first days on a new device) do not feed the baseline. A device swap starts a new baseline.
- [x] **Findings.**
  - Deviations measured in robust units, a persistence rule (how many days in a row), and patterns across metrics.
  - Each finding: kind, metrics, start, duration, strength and the data points behind it.
  - Thresholds live in a TOML rules file, not in code.
- [x] **Detection eval.**
  - On a fixed set of synthetic people: detection rate per scenario, false alarms per person per month, and detection delay in days.
  - A simple fixed-threshold baseline (population averages) as the comparison.
- [x] **Person report.** One self-contained HTML page per person: the findings with their evidence, then each metric against the usual range, with device and time-zone changes marked, a hover readout, a table view and dark mode.
- [x] **Safety rules.**
  - A rules file for red-flag patterns and forbidden content, meant to be written and reviewed by a health professional. Every threshold cites its source or is marked as a placeholder.
  - A red flag produces a fixed "talk to a doctor" message, with no model involved.
- [x] **Advice with checked evidence.**
  - A model writes advice from the findings only, as structured output: each sentence lists the finding ids it relies on.
  - Code checks every citation, removes unsupported sentences, and blocks diagnosis, medication and dosage. If the checks fail, a safe fallback message is shown.
- [x] **Advice eval.** Citation validity, safety-rule violations (the target is zero), correct escalation on red flags, and cost per person per month. Recorded answers, so it replays offline.
- [x] **Open Wearables adapter.** Read daily metrics from a self-hosted Open Wearables API.
  - [ ] Problems found on their side go upstream as issues or pull requests. Reported so far:
    - [#2186](https://github.com/the-momentum/open-wearables/issues/2186), a Compose setting that moves the port svix-server uses inside the network;
    - [#2187](https://github.com/the-momentum/open-wearables/issues/2187), the Apple Health XML import does not say which days it wrote;
    - [#2188](https://github.com/the-momentum/open-wearables/issues/2188), `sync.completed` does not carry the window the run covered.
- [x] **For product teams.** The first users are teams that build a product on wearable data: they need to see it work and to know how it fits their system.
  - [x] How to call it from code, and every field of what it returns, with an example that a test runs.
  - [x] A report that shows what the engine decided for a person and why, with the numbers behind it.
  - [x] A one-command demo with no network and no API key.
- [x] **Privacy.**
  - [x] A map of where the data goes, and no health values in error messages, logs or the advice note.
  - [x] A consent record per person, checked before any model call.
  - [x] Erasure of one person's data across every store, with a receipt.
  - [x] A retention limit, and how many days the advice needs, measured.
- [x] **Live updates.** Receive new-data notifications, bring the person's data up to date, say which days and findings changed, and ask a model again only when what it would see changed. Computing the whole person again takes milliseconds, so the saving is sought in model calls, not in computing fewer days.
  - [x] `update`: new rows for one person and period, merged, with what they changed.
  - [x] Measured on synthetic people whose data arrives day by day, late and revised: model calls needed, and the end state against computing everything at once.
  - [x] Notifications from Open Wearables: signature checked, then fetch and update.
- [x] **Packaging.** PyPI-ready metadata, a user guide and a release workflow on version tags.
  - [x] Metadata an index shows, `--version`, README links that work outside the repository, and a CI job that installs the built wheel in a clean environment and runs the demo.
  - [x] A guide for running bodybaseline in a product, task by task, with its commands run by a test.
  - [x] A release workflow on version tags that checks the version and the changelog, builds, tests the wheel and makes a GitHub release.
