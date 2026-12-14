# Running bodybaseline in a product

This guide is for the engineers who add bodybaseline to a product that works with wearable data. It goes task by task, in the order a product meets them. The [README](../README.md) is the reference: what each step does, and what was measured.

> Not a medical device. bodybaseline does not diagnose, and its output is not medical advice. Its safety rules are for a qualified health professional to set.

**How to read the commands.** A command after a `$` prompt runs on the demo person, so you can follow along before you have data of your own; replace the demo paths with yours. [tests/test_guide.py](../tests/test_guide.py) runs those commands in order on every change, in an empty folder with no keys set, and checks that they print what is shown here. A line `...` stands for lines left out. The output shown was produced on 2026-12-11 on an Apple M4 Pro with Python 3.12.2; the model's answer in it is the one recorded once for the demo. A command without a prompt needs Open Wearables, a key, or minutes of computing, so the test only reads it with bodybaseline's own parser: a renamed command or option still fails the test.

1. [Install](#1-install)
2. [Follow along with the demo person](#2-follow-along-with-the-demo-person)
3. [Own the rules](#3-own-the-rules)
4. [Bring in each person's data](#4-bring-in-each-persons-data)
5. [Record consent](#5-record-consent)
6. [Decide what one person sees](#6-decide-what-one-person-sees)
7. [Keep the data up to date](#7-keep-the-data-up-to-date)
8. [Measure a change before it ships](#8-measure-a-change-before-it-ships)
9. [Erase a person, and keep only recent days](#9-erase-a-person-and-keep-only-recent-days)
10. [Exit codes](#10-exit-codes)
11. [Before real people](#11-before-real-people)

## 1. Install

bodybaseline needs Python 3.12 or later. It uses the standard library, and the `anthropic` package only when it calls the Anthropic API.

```bash
git clone https://github.com/pedroarrudaa/bodybaseline.git
python3.12 -m venv .venv
.venv/bin/pip install ./bodybaseline
.venv/bin/bodybaseline --version
```

Each [GitHub release](https://github.com/pedroarrudaa/bodybaseline/releases) also carries the wheel, built and tested by CI. To pin a version, install that file instead of a clone:

```bash
.venv/bin/pip install bodybaseline-0.1.0rc1-py3-none-any.whl
```

Install the same version everywhere the product runs it, and keep `bodybaseline --version` with any result you record. The commands below assume `bodybaseline` is on the `PATH`, for example with the virtual environment activated.

## 2. Follow along with the demo person

```console
$ bodybaseline demo --no-open --out demo
bodybaseline demo: one synthetic person, with no network and no API key
...
```

This writes one synthetic person into `demo/`:

- `daily.csv`: 180 days of daily values, in the format a product keeps for each of its people;
- `consent.json`: a consent marked synthetic, standing in for the one a product records;
- `advice-demo.jsonl`: a model's answer, recorded once, which the commands below replay instead of calling a model;
- `truth.json`: the scenarios the person was generated with, which a product never has;
- `advice.json` and `report.html`: what the demo made of it.

## 3. Own the rules

Two files decide what bodybaseline does with the data:

- **`default.toml`, the detection rules:** the baseline window, the thresholds, how long a deviation must last, and the patterns across metrics. These are engineering defaults measured on synthetic people. Your engineers own them, and measure every change ([section 8](#8-measure-a-change-before-it-ships)).
- **`safety.toml`, the safety rules:** the red flags, the fixed messages, the forbidden content, and how many days of findings advice looks at. These are clinical decisions. A qualified health professional writes, reviews and signs them off for your product. The file ships with placeholders.

Copy both out of the package, into a folder the product versions:

```console
$ bodybaseline rules --out rules
wrote rules/default.toml: detection rules, version 2, for your engineers to tune and measure
wrote rules/safety.toml: safety rules, version 1, for a health professional to set and sign off
WARNING: 4 of 4 red-flag thresholds are placeholders and the file is not signed off. Not for use with real people until a health professional sets and signs them.
use them with --rules rules/default.toml --safety rules/safety.toml
```

For the safety file, the professional:

- replaces each `source = "placeholder"` with the value they chose and where it comes from: a guideline, a paper, or their own sign-off;
- reads the messages and the forbidden-content patterns. The patterns are English word lists, so advice in another language needs its own;
- sets `owner` and `reviewed_on`.

Until all of that is done, `bodybaseline safety` says so:

```console
$ bodybaseline safety --safety rules/safety.toml
Safety rules: rules/safety.toml, version 1
Owner: unassigned; reviewed: never
WARNING: 4 of 4 red-flag thresholds are placeholders and the file is not signed off. Not for use with real people until a health professional sets and signs them.
...
```

The other commands do not repeat this warning, so check for it before real people ([section 11](#11-before-real-people)).

- **Every command that takes them** gets both files: `--rules rules/default.toml --safety rules/safety.toml`. From code, `rules.load(path)` and `safety.load(path)`.
- **Raise `version`** at the top of a file whenever it changes. The findings JSON and every eval report name the version they were made with.

## 4. Bring in each person's data

bodybaseline reads one file of daily values: one row per person, local calendar day and metric. The columns and units are in the [README](../README.md#daily-data). There are two ways to fill it:

- **From Open Wearables:** `bodybaseline fetch` reads a user's daily summaries and writes them in this format ([README](../README.md#open-wearables)).

  ```bash
  export OPEN_WEARABLES_API_KEY=...   # from the developer portal; never passed as an argument
  bodybaseline fetch --url https://openwearables.example --user OPEN_WEARABLES_USER_ID --person p001 \
    --from 2026-07-01 --to 2027-01-10 --out data/p001.csv
  ```

- **From your own store:** write the same CSV, or build `daily.Observation` objects in code and call `daily.write(observations, path)`.

Then check the file. `check` prints counts only, never a value, so its output can go in an ordinary log:

```console
$ bodybaseline check demo/daily.csv
demo/daily.csv: 1 people, 694 values, 2026-01-05 to 2026-07-03
  p001       hrv_rmssd             173 of  180 days  missing   7  implausible  0  devices 2
...
```

**Keep one file per person.** Every command reads and writes whole files, so an update takes longer as the file grows. Measured on 2026-12-11 on an Apple M4 Pro (macOS 15.7.7, Python 3.12.2), on the 200 people of `bodybaseline synth --people 200 --days 180 --seed 7` (136,405 rows): an `update` of one person's last 7 days with one value changed took 2.35 s on the file of all 200 people, and 0.15 s on a file holding only that person. With nothing changed, it took 0.93 s and 0.14 s. Each time is the middle of three runs.

## 5. Record consent

A model writes advice for a person only when that person's latest consent event for `model_advice`, at the moment of the call, is a consent given. Otherwise no model is asked, and the person gets the fallback: a fixed message and the plain summaries of their findings. The product asks the person, keeps every answer as an event, and gives bodybaseline the events:

```json
{
  "schema": "bodybaseline.consent/1",
  "events": [
    {"person_id": "p001", "purpose": "model_advice", "action": "given", "at": "2027-01-10T09:30:00+01:00", "text_version": "advice-consent-v1"},
    {"person_id": "p002", "purpose": "model_advice", "action": "given", "at": "2027-01-11T18:02:00+01:00", "text_version": "advice-consent-v1"},
    {"person_id": "p002", "purpose": "model_advice", "action": "withdrawn", "at": "2027-02-01T07:45:00+01:00"}
  ]
}
```

- **`text_version`** names the wording the person agreed to. Keep every version of that text.
- **A change of mind is a new event.** The latest one counts. Here p002 gets no model advice from 1 February 2027 on, not even about an earlier day, because the check is made at the call.
- **Where the events live** is the product's choice. The advice JSON names the consent each model call relied on.

Without the events, the demo person gets the fallback:

```console
$ bodybaseline advise demo/daily.csv --as-of 2026-02-25 --rules rules/default.toml --safety rules/safety.toml \
    --replay demo/advice-demo.jsonl
p001, advice as of 2026-02-25: fallback
  findings considered: steps_low@2026-02-21, recovery_strain@2026-02-23

We could not write checked advice this time. Here is what changed in your data:
...
note: no consent in force for model advice (give the consent events with --consent)
```

## 6. Decide what one person sees

`advise` gives one person's answer for one day, from the data up to that day. Without `--as-of`, the day is the last one with data. `--json` writes what the product shows from:

```console
$ bodybaseline advise demo/daily.csv --as-of 2026-02-25 --rules rules/default.toml --safety rules/safety.toml \
    --consent demo/consent.json --replay demo/advice-demo.jsonl --json out/p001.json
p001, advice as of 2026-02-25: advice
  findings considered: steps_low@2026-02-21, recovery_strain@2026-02-23
  consent: given 2026-01-05T00:00:00+00:00, text synthetic
  model claude-opus-5: 3,552 input and 1,125 output tokens, 15.0 s
  judge, the same model: 4,245 input and 969 output tokens, 13.7 s
...
wrote out/p001.json
```

The product reads `kind` first. Every field is described in the [README](../README.md#use-it-from-your-code).

| `kind` | What the product shows |
|---|---|
| `escalation` | `text`: the fixed message from the safety file, to talk to a doctor. A red flag never reaches a model. |
| `no_findings` | `text`: nothing lasting changed recently. |
| `advice` | `sentences`, each with the ids of the findings it relies on, which are in `findings` with their data points. |
| `fallback` | `text`: the fixed message and the plain finding summaries. `note` says why: no consent in force, a failed call, an answer the checks rejected, or a judge that could not be asked. |

- **In production, a model instead of the recording.** `--backend api` calls Claude through the Anthropic API, `claude-opus-5-5` by default; `--model` picks another. `--backend claude-cli` runs on a personal Claude subscription and is for development on synthetic data.

  ```bash
  export ANTHROPIC_API_KEY=...   # never passed as an argument
  bodybaseline advise data/p001.csv --rules rules/default.toml --safety rules/safety.toml \
    --consent data/consent.json --backend api --json out/p001.json
  ```

- **No recordings with real people.** `--record` keeps model answers, which repeat numbers from the findings. Use it on synthetic people only ([privacy](privacy.md#model-recordings)).
- **Call a model only when needed.** The prompt holds the findings and not the date. While the findings stay the same, the last answer still stands, and `update` says when that changes ([section 7](#7-keep-the-data-up-to-date)).
- **The JSON is health data.** Log its `kind` and `note`, never the whole payload.
- **From code:** the same call, with the same result, is in the [README](../README.md#use-it-from-your-code).

To see why the engine decided what it did, the report shows the decision, the four steps behind it, the findings with their data points, and charts of the days before. It is for the team, not for the person, and it holds health data:

```console
$ bodybaseline report demo/daily.csv --as-of 2026-02-25 --rules rules/default.toml --safety rules/safety.toml \
    --consent demo/consent.json --replay demo/advice-demo.jsonl --out out/p001.html
p001 on 2026-02-25: advice; wrote out/p001.html
```

## 7. Keep the data up to date

Wearable data arrives late and gets revised. `update` makes one period of a person's file hold exactly what a fetch returned, and says what changed ([README](../README.md#live-updates)). Two things call it.

**Notifications.** `listen` receives what Open Wearables sends when a sync ends, checks the signature, fetches the person's days again, and updates the file. The [README](../README.md#notifications-from-open-wearables) says how to make the endpoint in Open Wearables.

```bash
export OPEN_WEARABLES_WEBHOOK_SECRET=whsec_...   # the endpoint's secret
export OPEN_WEARABLES_API_KEY=...
bodybaseline listen data/daily.csv --users data/users.json --url https://openwearables.example \
  --rules rules/default.toml --safety rules/safety.toml
```

The users file says which Open Wearables user is which person. Keep it readable by its owner only:

```json
{"schema": "bodybaseline.users/1", "users": [{"user_id": "OPEN_WEARABLES_USER_ID", "person_id": "p001"}]}
```

- **HTTPS in front.** `listen` speaks plain HTTP on `127.0.0.1:8090`. Put a reverse proxy that serves HTTPS in front of it.
- **One file for everyone.** `listen` keeps a single file for all the people in its users file, and handles one notification at a time. On a file of 200 people, each notification that changes data takes at least the 2.35 s measured in [section 4](#4-bring-in-each-persons-data), plus the fetch. It was run with one person, and larger groups were not measured.

**A nightly run.** Svix retries a notification for about 28 hours, so a product also runs `fetch` and `update` for each person every night, as a backstop. Each run covers the last 7 days and tomorrow, the same span `listen` fetches:

```bash
bodybaseline fetch --url https://openwearables.example --user OPEN_WEARABLES_USER_ID --person p001 \
  --from 2027-01-04 --to 2027-01-11 --out new/p001.csv
bodybaseline update data/p001.csv --new new/p001.csv --from 2027-01-04 --to 2027-01-11 \
  --rules rules/default.toml --safety rules/safety.toml --json changes/p001.json
```

- **Then ask a model only if needed.** `model_needed` in the `--json` file is true when what a model would see changed. Then call `advise` ([section 6](#6-decide-what-one-person-sees)). Otherwise, the last answer still stands.
- **One writer at a time.** `listen` and `update` do not lock the file. Two writes to the same file at once can lose one of them. Stop `listen` while the nightly run writes its file; Svix sends again the notifications that come meanwhile.

## 8. Measure a change before it ships

A change to the detection rules, the safety rules or the model changes what people see. Measure it on synthetic people whose truth is known, before and after. These are the people the README reports on:

```bash
bodybaseline synth --people 200 --days 180 --seed 7 --out cohort
bodybaseline eval cohort --out results/detection-shipped.md
bodybaseline eval cohort --rules rules/default.toml --out results/detection-ours.md
```

- **Detections and false alarms together.** Compare both, per scenario. A detection gained with more false alarms per person-month is a trade, not a win.
- **Do not tune on the people you report on.** The shipped rules were tuned on seed 1, and the README reports seed 7.

For the safety rules and the model, `advice-eval` measures escalation, the advice paths, and a sample of answers checked like `advise` checks them. With a model, it costs API calls. Recording is fine here, because the people are synthetic, and the recording replays offline with the same numbers:

```bash
bodybaseline synth --people 20 --scenario very_high_resting_heart_rate --out redflags
bodybaseline advice-eval redflags --rules rules/default.toml --safety rules/safety.toml
bodybaseline advice-eval cohort --rules rules/default.toml --safety rules/safety.toml \
  --backend api --record results/advice-ours.jsonl --out results/advice-ours.md
```

The code checks read citations, numbers, units, directions and whether a change goes on; the judge, a second call to the same model, reads what a sentence means. After any change of model or prompt, run `claims-eval` with `--judge-backend` to measure both on sentences whose truth is known, and have a person read a sample of the advice that would be shown.

## 9. Erase a person, and keep only recent days

`erase` removes one person from every file bodybaseline writes, and writes a receipt with no health value. Give it every folder that holds people's data, and the rules the product runs with, so that recorded prompts can be rebuilt and matched:

```console
$ bodybaseline erase p001 demo out --rules rules/default.toml --safety rules/safety.toml \
    --receipt receipts/erase-p001.json
p001: 8 files, 8 recognised
...
read again: p001 is in none of the recognised files
complete: yes
wrote receipts/erase-p001.json
```

`prune` keeps only the last days. Run it on a schedule:

```bash
bodybaseline prune data out --keep-days 90 --receipt receipts/prune-2027-01-10.json
```

- **How many days** is the product's decision. 90 is the shortest limit measured that changed no advice on the README's 200 people ([README](../README.md#privacy)).
- **Exit code 1** means `erase` or `prune` could not prove it is done. The receipt says why. Treat it as not done.
- **Not every copy is in reach.** bodybaseline reaches only its own files. Backups, the product's other stores, Open Wearables and the model provider are the product's to handle ([privacy](privacy.md#what-a-product-still-has-to-do)).

## 10. Exit codes

| Code | Meaning |
|---|---|
| 0 | Done. For `advise` this includes a fallback: read `kind` and `note`. |
| 1 | `erase` or `prune` could not prove it is complete. The receipt says why. |
| 2 | It could not run: a file that cannot be read, rules or consent events that do not parse, a model backend that cannot start, Open Wearables out of reach, or wrong arguments. The message names the file, line and field, never a value. |

## 11. Before real people

- [ ] **The safety file is set and signed off.** In the product's CI, this line fails while it is not:

  ```bash
  ! bodybaseline safety --safety rules/safety.toml | grep WARNING
  ```

- [ ] **Consent is asked,** its wording is versioned, and the events go to every `advise`.
- [ ] **The model provider** has an agreement with the product that covers health data. Use `--backend api` without `--record`.
- [ ] **Logs hold no health data.** The `anthropic` logger stays at INFO or above. Only `kind` and `note` are logged from the advice. Error trackers do not record local variables ([privacy](privacy.md#logs-from-the-libraries-bodybaseline-calls)).
- [ ] **`listen` sits behind HTTPS,** its secret and the API keys come from the environment, and the users file is readable by its owner only.
- [ ] **Scheduled jobs:** the nightly `fetch` and `update`, and `prune`. Every erasure keeps its receipt.
- [ ] **Every rules change was measured** ([section 8](#8-measure-a-change-before-it-ships)), and results are kept with the rules versions and `bodybaseline --version`.

The full list of what a product owns is in [docs/privacy.md](privacy.md#what-a-product-still-has-to-do).
