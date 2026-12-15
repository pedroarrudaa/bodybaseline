# Privacy: where the data goes

bodybaseline works on health data: one person's daily values from their wearables, and everything derived from them. This page says what each command writes, what leaves the machine, where health values never appear, and what a product that runs bodybaseline on real people still has to do itself.

It covers the Privacy milestone (see [ROADMAP.md](../ROADMAP.md)): where the data goes, consent before a model call, erasing one person, and keeping only the last days. It also covers `listen`, which receives notifications from Open Wearables.

## What holds health values

Health values appear in what a command is asked to produce. That is the point of the command.

| Output | Health values | What is in it |
|---|---|---|
| A daily data file (CSV or JSON), read by every command and written by `fetch`, `update` and `listen` | yes | person id, day, metric, value, unit, source, device, time zone |
| `baseline`, printed | yes | one metric day by day: value, usual level, spreads from usual |
| `findings`, printed or `--json` | yes | each finding with its summary; with `--evidence` or `--json`, the daily values behind it |
| `advise`, printed or `--json` | yes | the advice, the findings it used with their evidence, the sentences the checks removed and why |
| `report --out` | yes | all of the above for one person, with charts of the daily values |
| A consent file (`--consent`), written by the product | no | each person's consent events: given or withdrawn, when, and the version of the text |
| `--record` file | yes | per model call: the model, its answer (which repeats numbers from the findings), tokens, time, a SHA-256 key of model, system prompt and prompt, and the person's random mark; no person id and no prompt (see [Model recordings](#model-recordings)) |
| The subjects map of a recording, `NAME.subjects.json` or `--subjects` | no | each person id and its random mark; created readable by its owner only |
| The users file of `listen` (`--users`), written by the product | no | each Open Wearables user id and the person id it stands for |
| `rules --out`, the rules files it copies | no | thresholds, patterns and fixed messages; nothing about any person |
| `check`, printed | no | counts per metric: days, missing days, devices, implausible values |
| `fetch`, printed | no | counts of rows read and left out |
| `erase`, printed, and its receipt | no | the person id, the files, what was removed and left in each, and a SHA-256 of each file before and after |
| `update`, printed and `--json` | no | the person id, the period, counts of rows added, changed and removed, the days whose result changed, finding and red-flag ids, and the advice path |
| `listen`, printed | no | for each notification: the time, its type, and what `update` prints; when one is refused, the status and the reason. No address and no user id |
| `prune`, printed, and its receipt | no | the number of days kept and the first day kept, the files, what was removed and left in each, and a SHA-256 of each file before and after |
| `synth`, `demo`, `eval`, `advice-eval`, `retention-eval`, `live-eval` | synthetic only | the four evals need a truth file, which only `synth` writes; `synth` also writes a consent marked synthetic for each person |

## Where they never appear

Diagnostics are written to be logged and pasted into bug reports, so they carry no health values:

- **Error messages**, raised or printed on stderr, name the file and the line or record, the field, and what was expected there. They never repeat what a cell holds: in a row with a missing cell, the value moves into another column. For example, `daily.csv:3: value is not a number`, or `daily.csv:3: same person, day and metric as daily.csv:2`.
- **A failed model call** is reported by its HTTP status and error type (`API error 529 (overloaded_error)`) or by the exit code of `claude -p`. Never by the text that came back, which can quote the prompt.
- **A failed Open Wearables read** is reported by its endpoint and HTTP status. Never by the response body.
- **The advice `note`**, which says why the advice fell back, follows the same rule. A product can log it.
- **Logs**: bodybaseline writes none.

[tests/test_privacy.py](../tests/test_privacy.py) keeps this true. It plants a marker value in broken data files, in failing model calls (the API and the CLI) and in failing Open Wearables responses. Then it runs the commands and fails if the marker shows up on stderr, in a log record at any level, or in the note.

## What leaves the machine

Three things use the network, and only when asked.

**A model call** happens in `advise`, `report` and `advice-eval` with `--backend api` or `--backend claude-cli`. It happens only when the person has no red flag, has a finding in the last 14 days (`lookback_days` in the safety rules), and has a consent in force (see [Consent](#consent)). It sends:

- the system prompt, which is fixed text with no data in it;
- for each recent finding, its id (its kind and the day it was confirmed, such as `recovery_strain@2026-02-23`), its metrics, whether it is still going on, and its summary: the dates, the average over the period, the usual level and the difference.

When the answer has sentences that pass the code checks, a second call goes to the same model: the judge, which confirms each sentence or does not. It sends a fixed system prompt, the same findings, and those sentences with the ids they cite.

Neither call sends the person id, the date of the advice, the daily values, the device, the source or the time zone. With `--backend api` the request goes to the Anthropic API, under the data terms of the account that holds the key. With `--backend claude-cli` it goes through Claude Code, with no tools, no MCP servers and no session saved on disk. Each call runs in a new, empty folder: from a project folder, Claude Code would add the project's CLAUDE.md and memory to what the model reads. Answers recorded before 2026-12-15 were made from the project folder, with that extra context.

**`fetch`** sends GET requests to the Open Wearables server given in `--url`: the user id and the date range in the URL, and the API key in a header. The answer is written only to the `--out` file.

**`listen`** receives notifications on the address given (`127.0.0.1:8090` by default) and, for each one it acts on, sends the same GET requests as `fetch` for the person's days. Its Open Wearables endpoint is meant to subscribe only to `sync.completed` and `sync.data_type.completed`, which carry no health value. A notification is checked against the endpoint's secret before it is read. Of what it says, only its type, its user id and the days a run wrote are used; the body is not kept or printed. A notification that carries samples, if one comes anyway, is read only to see its type, and dropped.

Nothing else goes out: no telemetry, no update check. `demo` and the tests make no call outside the machine.

## Consent

No model sees a person's findings, and no model-written text is shown to them, without their consent in force at that moment.

- **Events, not a flag.** The product asks each person and keeps every answer as an event: consent given, with the version of the text the person agreed to, or consent withdrawn, each with its time and a UTC offset. A person can give, withdraw and give again; the history stays, so it can be shown later what was in force when.
- **Checked at the call.** Right before a model call, `advise` takes the person's latest event for the purpose `model_advice` at that moment. Unless it is a consent given, no model is asked: the person gets the fixed fallback message with the plain finding summaries, and the note says `no consent in force for model advice`. The check is made at the call, not on the date of the advice, so a person who withdrew today is not sent to a model again, even for advice about an earlier day.
- **For every model, a recording included.** A replayed answer was also written by a model from these findings, so the same rule applies: one rule, with no exception to explain.
- **Named in the answer.** The advice JSON carries `consent`, with the moment the consent was given and the version of the text, whenever a model was asked.
- **Other purposes.** Events for other purposes can sit in the same store; only `model_advice` is read.
- **Synthetic people.** They cannot consent. `synth`, the demo and `advice-eval` use a consent marked `synthetic`, so they run the same code path as a product.

The file `--consent` reads:

```json
{
 "schema": "bodybaseline.consent/1",
 "events": [
  {"person_id": "p001", "purpose": "model_advice", "action": "given", "at": "2026-01-05T09:30:00+01:00", "text_version": "2026-01"},
  {"person_id": "p001", "purpose": "model_advice", "action": "withdrawn", "at": "2026-12-01T10:00:00+01:00"}
 ]
}
```

From code, pass the person's events as `consent.Event` objects: `advice.advise(..., consent=events)`. Without any, no model is asked.

## Model recordings

`--record FILE` keeps every model call, so that tests and demos can replay it offline. A row holds the model, the answer, tokens, time and a SHA-256 key of the model, the system prompt and the prompt. It does not hold the prompt or the person id.

- **A random mark instead of the person.** When `advise` makes the call, the row also carries the person's mark: 32 hex characters from Python's `secrets`, made the first time the person is recorded. It has no relation to the person id, so it cannot be worked out from it.
- **The map kept apart.** Which mark belongs to whom is written only in the subjects map: `NAME.subjects.json` next to the recording, or the file given with `--subjects`. It is created readable by its owner only (mode 600), and it can be kept somewhere else than the recording, with tighter access.
- **What the mark does not do.** It is a pseudonym, not anonymity. One person's rows share one mark, so they can be linked to each other. Anyone with the map, or with the person's daily data to rebuild the prompt keys, can link them to the person. A recording of real people is still personal data under the GDPR. With real people, do not record at all: recordings are for tests and demos.
- **Erasure.** `erase` removes the person's rows by their mark and their entry from the map (see below). After that, the map no longer leads to them from a copy of their rows left elsewhere, unless a copy of the map was kept too.

## Erasing one person

`bodybaseline erase PERSON PATH... --receipt FILE` removes one person from the files and folders given.

- **What it recognises.** Every kind of file bodybaseline writes:
  - daily data (CSV or JSON);
  - consent events;
  - `findings --json`;
  - the advice JSON;
  - the report;
  - model recordings and their subjects maps;
  - the users file of `listen`, so that a person erased is not fetched again;
  - the truth file of synthetic people.

  It also recognises the receipt of an earlier `erase` or `prune`, which it keeps. It knows each one by its columns, its `schema` field, or the `generator` tag of the report.
- **Only that person.** It removes the person's rows, events or entries and leaves everyone else's as they were. The CSV lines of other people stay the same, byte for byte. The advice JSON and the report are about one person, so a file of theirs is deleted.
- **Nothing passed over in silence.** A file it does not recognise, such as a note or a copy in another format, is listed as not checked and left alone.
- **Everything read before anything changes.** A model recording holds no person id. A row with a random mark is matched through the subjects maps given: the person's rows go, and rows with someone else's mark stay. A row with no mark, or with a mark that no map given explains, is matched by rebuilding the person's prompts from their daily data: from each daily file alone, and from all of them together. The judge's prompt holds the sentences of an answer, so it is rebuilt from each recorded answer to one of those prompts. Then every change is made, the person's entry in the map included. Each file is rewritten in one step, keeping its permissions, so a crash leaves the old file or the new one, never half of each. A file that cannot be changed does not stop the others.
- **Read again.** After the changes, every file is read again to count what is left of the person.
- **The receipt** names the person and the moment, and gives for each file its kind, what was found and removed, what was left, and a SHA-256 of the file before and after. It holds no health value. It is the one record of the person that the erasure leaves on purpose, so that it can be shown later what was done. How long to keep it is the product's decision.
- **Complete, or not.** The receipt says `complete: true`, and the command exits with 0, only when every file was recognised, changed where needed and read again without the person. It says no, and exits with 1, when:
  - a file was not checked;
  - a file could not be changed;
  - a recording keeps rows that cannot be shown to be someone else's.

  A marked row whose map was not given, or a row with no mark made with other rules or another version of the prompt, could still be the person's. Give the map with the recording, or delete the recording to be sure. With real people, do not record at all.
- **`--dry-run`** counts what would be removed and changes nothing.

What it cannot reach:

- backups;
- copies of these files anywhere else;
- the product's own database and logs;
- what was already sent to a model provider, which falls under the provider's terms.

Deleting a file also does not wipe the disk blocks it used; encryption at rest is what keeps those unreadable.

## Keeping only the last days

How long to keep health data is the product's decision. `bodybaseline prune PATH... --keep-days N --receipt FILE` applies it to the files and folders given. It keeps `N` days up to today, today included, and removes what is about an earlier day. `--today DATE` counts back from another day, for tests and synthetic data.

| File | What happens |
|---|---|
| Daily data (CSV or JSON) | Rows from before the first day kept are removed. The rows kept stay as they were, byte for byte. A row whose day cannot be read is kept and named, and the pruning is not complete. |
| The advice JSON, `findings --json`, the report | These are pictures of one moment, made again from the data kept. A file that holds any earlier day is deleted whole. The JSON files are dated by every `day`, `start`, `end`, `confirmed_on` and `as_of` in them. The report is dated by its `bodybaseline-data-from` tag, the first day it shows; a report without the tag cannot be dated. |
| Model recordings | Rows have no date. They are kept, and the pruning is not complete: delete the recording to be sure. |
| Consent events, subjects maps, the users file of `listen`, receipts of `erase` and `prune` | Kept as they are. They hold no health value and are the record of what was allowed and done. `erase` removes a person from them. |
| The truth file of synthetic people | Kept: it is synthetic, and says how the data was made. |

The rest works as in `erase`:

- every file is read before anything changes;
- each change is written in one step and keeps the file's permissions;
- every file is read again afterwards;
- `--dry-run` counts and changes nothing.

The receipt says complete, and the command exits with 0, only when every file was recognised, changed where needed, and read again with no earlier day and nothing that cannot be dated. It holds counts and hashes. It does not hold the day anyone's data or findings began.

Because a report shows every day of the person's history, a report kept on disk is deleted by the next `prune` that cuts into that history. Make reports when they are needed rather than keeping them.

How many days to keep was measured with `bodybaseline retention-eval`, on 200 synthetic people over 180 days (see the README):

- With 90 days kept, no person was shown anything different on any day.
- With 60 days, one person-day of 24,000 changed: a sleep-debt finding of 23 days started two days earlier, so its summary moved by a few minutes.
- Under 45 days, escalations change, because one red flag compares a day with the person's usual level, which needs history.

These are synthetic people. A real finding that lasts longer than theirs needs more days to be described exactly. With fewer days than the advice needs, a person looks like a new user with too little history, and the advice finds less.

What it cannot reach is the same as for `erase`: backups, copies elsewhere, the product's own stores and logs, and what was already sent to a model provider.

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
- **Retention everywhere else.** Run `prune` on bodybaseline's files on a schedule, and apply the same limit to the product's own stores, Open Wearables included, and to backups.
- **Erasure everywhere else.** Backups, copies, the product's own stores and logs, and a request to the model provider where its terms allow one. Keep the receipts.
- **Asking for consent.** The wording, the versions of that text, and where the events are kept. bodybaseline checks the events; it does not ask the person.
- **The model provider.** Before real data goes to `--backend api`, have an agreement with the provider that covers health data, and check how long the provider keeps requests. `--backend claude-cli` runs on a personal Claude subscription and is meant for development on synthetic data.
- **The advice payload.** The JSON from `advise --json` is health data. Log its `kind` and `note`, not the payload.
- **Logging and error tracking,** as described above.
- **The listener's address.** `listen` speaks plain HTTP. Put it behind a reverse proxy that serves HTTPS, keep the endpoint's secret out of arguments and logs, and keep the users file readable by its owner only.
