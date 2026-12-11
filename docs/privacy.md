# Privacy: where the data goes

bodybaseline works on health data: one person's daily values from their wearables, and everything derived from them. This page says what each command writes, what leaves the machine, where health values never appear, and what a product that runs bodybaseline on real people still has to do itself.

It covers the first part of the Privacy milestone. Consent before a model call, erasing one person, and a retention limit come next (see [ROADMAP.md](../ROADMAP.md)).

## What holds health values

Health values appear in what a command is asked to produce. That is the point of the command.

| Output | Health values | What is in it |
|---|---|---|
| A daily data file (CSV or JSON), read by every command and written by `fetch` | yes | person id, day, metric, value, unit, source, device, time zone |
| `baseline`, printed | yes | one metric day by day: value, usual level, spreads from usual |
| `findings`, printed or `--json` | yes | each finding with its summary; with `--evidence` or `--json`, the daily values behind it |
| `advise`, printed or `--json` | yes | the advice, the findings it used with their evidence, the sentences the checks removed and why |
| `report --out` | yes | all of the above for one person, with charts of the daily values |
| `--record` file | yes | per model call: the model, its answer (which repeats numbers from the findings), tokens, time, and a SHA-256 key of model, system prompt and prompt; no person id and no prompt |
| `check`, printed | no | counts per metric: days, missing days, devices, implausible values |
| `fetch`, printed | no | counts of rows read and left out |
| `synth`, `demo`, `eval`, `advice-eval` | synthetic only | `eval` and `advice-eval` need a truth file, which only `synth` writes |

## Where they never appear

Diagnostics are written to be logged and pasted into bug reports, so they carry no health values:

- **Error messages**, raised or printed on stderr, name the file and the line or record, the field, and what was expected there. They never repeat what a cell holds: in a row with a missing cell, the value moves into another column. For example, `daily.csv:3: value is not a number`, or `daily.csv:3: same person, day and metric as daily.csv:2`.
- **A failed model call** is reported by its HTTP status and error type (`API error 529 (overloaded_error)`) or by the exit code of `claude -p`. Never by the text that came back, which can quote the prompt.
- **A failed Open Wearables read** is reported by its endpoint and HTTP status. Never by the response body.
- **The advice `note`**, which says why the advice fell back, follows the same rule. A product can log it.
- **Logs**: bodybaseline writes none.

[tests/test_privacy.py](../tests/test_privacy.py) keeps this true. It plants a marker value in broken data files, in failing model calls (the API and the CLI) and in failing Open Wearables responses. Then it runs the commands and fails if the marker shows up on stderr, in a log record at any level, or in the note.

## What leaves the machine

Two things use the network, and only when asked.

**A model call** happens in `advise`, `report` and `advice-eval` with `--backend api` or `--backend claude-cli`. It happens only when the person has no red flag and has a finding in the last 14 days (`lookback_days` in the safety rules). It sends:

- the system prompt, which is fixed text with no data in it;
- for each recent finding, its id (its kind and the day it was confirmed, such as `recovery_strain@2026-02-23`), its metrics, whether it is still going on, and its summary: the dates, the average over the period, the usual level and the difference.

It does not send the person id, the date of the advice, the daily values, the device, the source or the time zone. With `--backend api` the request goes to the Anthropic API, under the data terms of the account that holds the key. With `--backend claude-cli` it goes through Claude Code, with no tools, no MCP servers and no session saved on disk.

**`fetch`** sends GET requests to the Open Wearables server given in `--url`: the user id and the date range in the URL, and the API key in a header. The answer is written only to the `--out` file.

Nothing else goes out: no telemetry, no update check. `demo` and the tests make no call outside the machine.

## Logs from the libraries bodybaseline calls

These were checked with `anthropic` 2.20.0 on 2026-12-11:

- At INFO level, each request to the Anthropic API logs one line: the URL and the HTTP status.
- At DEBUG level, the `anthropic._base_client` logger also writes the full request, prompt included. That means the finding summaries go into the log.

With real data, keep the `anthropic` logger at INFO or above, and do not set `ANTHROPIC_LOG=debug`:

```python
import logging

logging.getLogger("anthropic").setLevel(logging.INFO)
```

Error trackers that record the local variables of each stack frame would record health values from whichever frame they catch. Turn that option off in the processes that run bodybaseline.

## What a product still has to do

bodybaseline reads and writes files and keeps nothing else. A product that runs it on real people owns:

- **Storage.** Encrypt every output in the first table at rest, limit who can read it, and treat backups the same way.
- **The model provider.** Before real data goes to `--backend api`, have an agreement with the provider that covers health data, and check how long the provider keeps requests. `--backend claude-cli` runs on a personal Claude subscription and is meant for development on synthetic data.
- **The advice payload.** The JSON from `advise --json` is health data. Log its `kind` and `note`, not the payload.
- **Logging and error tracking,** as described above.
