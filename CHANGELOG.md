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
- Advice with checked evidence (`bodybaseline advise`, and an Advice section in `report`).
  - A red flag gives the fixed escalation message, and no recent finding gives a fixed message; neither calls a model.
  - Otherwise a model writes sentences from the findings only, as structured output, each citing finding ids.
  - Code removes a sentence that cites nothing, cites an unknown finding, uses a number that is not in the findings it cites, or goes past the sentence limit.
  - Forbidden content anywhere replaces the whole answer with the fallback message and the plain finding summaries.
  - `--as-of` gives the advice for a past date from the data up to that date.
  - `--backend`, `--model`, `--record` and `--replay` choose the model or a recording.
  - A recorded demo answer is in `recordings/`.
- Advice eval (`bodybaseline advice-eval`), with no model:
  - The advice path of every person and day: escalation, no recent finding, or a model call.
  - Escalation of red-flag scenarios, and escalations outside them.
  - Prompts a product would send per person-month when it reuses answers for unchanged findings.
- Advice eval with a model or a recording:
  - A seeded sample of those prompts goes through the same checks as `advise`.
  - Measured: valid citations, removed sentences by reason, answers with forbidden content, forbidden content in shown text, tokens and cost at list price.
- `bodybaseline fetch` reads daily metrics from a self-hosted Open Wearables API: sleep, resting heart rate and HRV from the recovery summary, steps from the activity summary, and each day's UTC offset from the sleep summary. It follows every page and takes the API key from `OPEN_WEARABLES_API_KEY`. It prints counts only.
  - HRV given only as SDNN, and a second row for the same day and metric, are left out and counted.
  - A row that names no device is taken to come from the device its provider last named for the same metric, so a WHOOP recovery score stored without a data source does not start a new baseline.
- `bodybaseline demo` runs everything on one synthetic person, with no network and no API key, writes every file into one folder and opens the report. The recorded demo answer now ships inside the package (`bodybaseline/recordings/`), so the demo also works after installing.
- README section "Use it from your code": how a product calls bodybaseline for one person and day, and every field of what it gets back. A test runs the example as written.
- [docs/privacy.md](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/privacy.md), a map of the data: what each command writes, what leaves the machine, what the Anthropic SDK logs, and what a product still has to do itself.
- `tests/test_privacy.py` plants a marker value in broken data files, failing model calls and failing Open Wearables responses. It checks that the marker never reaches stderr, a log record at any level, or the advice note.
- Consent before every model call (`bodybaseline/consent.py`).
  - A product keeps each person's answers as events: consent given for `model_advice`, with the version of the text, or withdrawn. `advise(..., consent=events)` and `--consent FILE` on `advise` and `report` take them.
  - Right before a model call, the person's latest event at that moment decides. Without a consent in force, no model is asked, a recording included, and the person gets the fallback with the note `no consent in force for model advice`.
  - The check is made at the call, not on the date of the advice, so a withdrawal also stops advice about earlier days.
  - The advice JSON names the consent a model call relied on (`consent`: `given_at`, `text_version`), and the report shows it in the model step.
  - `synth` and the demo write `consent.json` with a consent marked synthetic for each person; `advice-eval` uses the same. The replayed advice eval gives the same numbers as before.
- `bodybaseline erase PERSON PATH... --receipt FILE` removes one person from every file bodybaseline writes (daily data, consent, findings, advice, reports, model recordings, synthetic truth) and leaves everyone else as they were.
  - Model recording rows hold no person id. They are matched by the person's random mark (below), and rows without one by rebuilding the person's prompts from their daily data.
  - Each file is rewritten in one step and keeps its permissions; a file that cannot be changed does not stop the others.
  - Every file is read again afterwards. The receipt gives, for each file, what was removed and what is left, with a SHA-256 before and after, and no health value.
  - The erasure is called complete, with exit code 0, only when every file was recognised, changed and found clear. A file it does not recognise, a file it could not change, or a recording that keeps rows that cannot be shown to be someone else's makes it incomplete, with exit code 1.
  - `--dry-run` shows what would be removed and changes nothing.
- `bodybaseline prune PATH... --keep-days N --receipt FILE` keeps only the last `N` days, today included (`--today` counts back from another day).
  - Daily rows from before the first day kept are removed; the rows kept stay as they were.
  - The advice JSON, `findings --json` and the report are deleted whole when they hold an earlier day.
  - Consent events, subjects maps and receipts are kept; `erase` removes a person from them.
  - As in `erase`: everything is read before anything changes, each file is rewritten in one step, every file is read again, and `--dry-run` changes nothing. The pruning is complete, with exit code 0, only when nothing earlier and nothing that cannot be dated is left. Model recordings have no dates, so a recording with rows keeps it incomplete.
  - The receipt (`schema: bodybaseline.retention/1`) gives counts and SHA-256 hashes, with no health value and not the day anyone's data or findings began.
- `bodybaseline update FILE --new ROWS --from DAY --to DAY` brings one person's daily file up to date with the rows a fetch returned for a period, and says what changed.
  - The period ends up holding exactly the new rows: new values are added, values that differ replace the old ones, and values gone at the source are removed. Everything else stays byte for byte.
  - The new file is read back and checked before it replaces the old one, and keeps its permissions. With nothing changed, nothing is written.
  - The person is computed again in full and compared with before: rows added, changed and removed, the days whose result changed, findings and red flags new, changed or no longer found, and whether a model is needed again, which is only when the prompt it would see is different. `--json` writes the same. No value is printed or written.
- `bodybaseline listen DATA --users FILE --url URL` receives Open Wearables notifications and keeps a daily file up to date.
  - It acts on `sync.completed` and `sync.data_type.completed`, which carry no health value. Notifications with samples are not needed, and one that comes is ignored.
  - Each notification is checked before it is read: its Svix signature with the endpoint's secret (`OPEN_WEARABLES_WEBHOOK_SECRET`), and a timestamp within five minutes.
  - The person's days are fetched again (the span a run wrote, with a day on each side, or the last 7 days and tomorrow) and merged with `update`. The answer is 204 only once the file is written; when Open Wearables cannot be read it is 503, so that Svix sends the notification again.
  - The users file (`schema: bodybaseline.users/1`) says which Open Wearables user is which person. It is read again for every notification; `erase` removes a person from it, and `prune` keeps it.
  - It prints the time, the type and what `update` prints, never a value, a user id or an address.
  - Checked against Open Wearables at commit 97ecd5a with its Svix server, on a synthetic user sending Apple Health exports: the file kept up by notifications equalled a fresh `fetch`.
- `bodybaseline live-eval` measures `update` on synthetic people whose data arrives day by day: one update a day per person, fetching the last 7 days, once with every value on time and once with a share of values late or first provisional and revised. It counts model calls when the prompt changed against a call on every update with new rows, findings and red flags that appeared, moved to another first day or were taken back, whether the end state equals computing everything at once, and the time per update. On the 200-person test cohort with 20% of values late and 5% revised: 935 model calls instead of 3,533, 17 findings and 1 red flag taken back later, 200 of 200 end states equal, 4.3 ms per update at the median. Reports in `docs/results/live-2026-12-11.md` and `docs/results/live-redflags-2026-12-11.md`.
- `bodybaseline retention-eval` measures how many days of history the advice needs. For every person and day of a synthetic cohort it compares the advice from all the data with the advice from only the last N days, on the path and the exact prompt. On the 200-person test cohort, 90 days kept changed nothing, 60 days changed one person-day of 24,000, and under 45 days escalations changed. Reports in `docs/results/retention-2026-12-11.md` and `docs/results/retention-redflags-2026-12-11.md`.
- Model recordings name people by a random mark.
  - A call that `advise` makes for a person is recorded with that person's mark: 32 random hex characters, not derived from the id. The map from marks to people is a separate file, `NAME.subjects.json` next to the recording or `--subjects FILE`, created readable by its owner only.
  - `erase` recognises the map. It removes the person's rows by their mark and their entry from the map, and keeps rows marked as someone else's. With the map, a recording can be erased without the person's daily data.
  - The receipt counts, for each recording, the rows left marked as someone else's (`rows_left_marked_as_someone_elses`) and the rows left that cannot be attributed (`rows_left_unattributed`).
- A negative control in `bodybaseline eval`: the same findings scored against another person's scenarios (each person gets those of the person 1 to 5 places after them, pooled), in the report and in `--json` as `negative_control`. On the test cohort, personal detection falls to 6 to 7 % per scenario, against 77 to 97 % with each person's own.
- `bodybaseline synth --same-levels` gives everyone the same usual levels and leaves everything else as the seed draws it, to show how much a result owes to people differing in their levels. On the test cohort made this way, the population reference detects as much as personal baselines or more.
- `bodybaseline --version` prints the installed version.
- `bodybaseline rules --out DIR` copies the shipped detection and safety rules into a folder, so that a product owns and versions its own, and a health professional gets the safety file to set and sign off. It never writes over a file that is already there.
- [docs/guide.md](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/guide.md), for running bodybaseline in a product, task by task: install, own the rules, bring in data, record consent, decide what one person sees, keep the data up to date, measure a change, erase and prune, exit codes, and a list to go through before real people.
  - `tests/test_guide.py` runs every command the guide shows after a prompt, in order, in an empty folder with no keys set, and checks that it prints what the guide shows. It reads the other commands with the CLI's own parser, with no abbreviated options, reads the JSON examples with the code that reads such files, and follows every link.
  - Measured for the guide: on the 200 people of the test cohort, an `update` of one person's last 7 days with one value changed took 2.35 s on the file of all 200 and 0.15 s on a file of that person alone. So the guide keeps one file per person, and states the limit of `listen`, which keeps one file for everyone.
- Package metadata for an index: keywords, classifiers, and links to the code, the changelog and the issues.
- A `package` job in CI builds the wheel and the source distribution and checks their metadata with `twine check --strict`. It installs the wheel in a clean environment, where it checks that `bodybaseline --version` gives the version in `pyproject.toml` and runs `bodybaseline demo` from an empty folder, and runs the tests that the source distribution carries. It is its own workflow (`package.yml`), which CI and releases both call.
- A release workflow on version tags (`release.yml`).
  - It makes releases from main only, and `scripts/release.py` checks that the tag, `pyproject.toml` and `CHANGELOG.md` agree: a tag `vX.Y.Z` needs version `X.Y.Z` and a dated section `## [X.Y.Z] - YYYY-MM-DD`, whose text becomes the notes.
  - It builds and tests the package once, with the package workflow, and makes a GitHub release of exactly those files.
  - A tag such as `vX.Y.Zrc1` makes a pre-release, with the "Unreleased" section as notes.
  - Publishing to PyPI is off. It runs only for a final release, when the repository variable `PUBLISH_TO_PYPI` is `true` and PyPI trusts the workflow (trusted publishing, with no token stored).
  - How to release is in CONTRIBUTING.md.
- Claim check in advice: a sentence whose claims its cited findings contradict is removed, with the reason "contradicts the cited findings". It reads a number's metric from its unit, a number after "usual" as the usual level, the direction told beside a metric or a number, and whether a change is said to go on; directions inside a condition are not claims.
- `bodybaseline claims-eval`: wrong sentences the advice checks let through and true ones they block, before and after the claim check. With `--replay`, also the sentences of recorded model answers and mistakes made from them. No model is called.

### Changed

- The advice JSON carries `schema: bodybaseline.advice/1` and the findings JSON `schema: bodybaseline.findings/1`, and the report names its person in a `meta` tag, so that each can be recognised. The report also gives the first day it shows (`bodybaseline-data-from`), so that it can be dated.
- Error messages and the advice note no longer carry health values.
  - A data error names the file, the line or record, the field and what was expected, and never repeats what a cell holds. A duplicate row is named by its line and the line it repeats.
  - A failed model call gives the HTTP status and error type, or the exit code of `claude -p`, but not the text that came back.
  - A failed Open Wearables read gives the endpoint and HTTP status, with a hint for 401, 403 and 404, but not the response body. A row that cannot be read stops `fetch` with a message instead of a traceback.

- A red flag now counts while it is present in the lookback window, however long ago it was confirmed. Before, a red flag confirmed more than 14 days earlier stopped escalating even when it was still present.
- The advice prompt no longer contains the date, and it says whether each finding is ongoing or has ended. The prompt now stays the same while the findings do not change, so an answer can be reused.
- In the number check, an ISO date counts as one token. Before, a date such as 2026-04-09 made a loose "9" look supported.
- `bodybaseline report` now shows one person on one day, for the team building a product: the decision and the four steps behind it (red flags, recent findings, the model, the checks), what the person would see, the findings with their data points, charts of the last `--window` days (default 56) up to that day, and the JSON a product receives. Data after the report's day is left out, and the advice is always included: without a model, recent findings show the fallback.
- The advice JSON (`advise --json`, `Advice.as_dict()`) now carries the findings themselves, with their evidence, instead of only their ids, so a product gets what to show and why in one object.
- `claude -p` runs on `claude-opus-5` by default, since the CLI does not accept the 5.5 id. A replay with no model given uses the only model in the recording.
- The license is declared as an SPDX expression (`license = "MIT"`), which needs setuptools 77 or later to build. The table form it replaces is deprecated.
- The README links to files and the image by their full GitHub address, so they also work where the README is shown outside the repository, such as a package index. A test checks that every such link points to a file in the repository.
- The source distribution now carries the tests, the docs, the changelog, the roadmap and the contributing guide, so that it can be checked on its own.
- A time zone can be a fixed offset such as `UTC+02:00`, for sources that give only the offset.
- Rules version 2, tuned on the development cohort (seed 1): sleep uses the mean score of 7 nights (threshold 1.25, 3 days), and a resting-heart-rate finding needs 4 days instead of 3.
