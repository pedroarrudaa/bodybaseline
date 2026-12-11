# bodybaseline

Wearables measure sleep, resting heart rate, heart-rate variability and steps every day. bodybaseline turns that stream into something a person can act on. It learns what is normal for each person, finds the deviations that matter, backs every finding with the data that supports it, and keeps any advice inside safety rules.

> **Not a medical device. It does not diagnose, and it is not medical advice.** It is an engineering toolkit for products that work with wearable data. Its safety rules are meant to be written and reviewed by a qualified health professional. All test and demo data is synthetic.

## Why

Collecting wearable data is largely solved: open-source and commercial APIs unify dozens of devices into one format, for example [Open Wearables](https://github.com/the-momentum/open-wearables). The hard part comes after. Products built on this data tend to fail in the same three ways:

- **False alarms.** A population average says nothing about one person. A resting heart rate that is high for one person is normal for another, and a missing night of data, a new device or a flight across time zones looks like a change when it is not.
- **Claims without evidence.** An assistant says "your recovery is poor" without showing which numbers led there.
- **Unsafe advice.** Free text from a language model drifts into diagnosis, medication or reassurance it cannot give.

bodybaseline addresses each one in code, and measures how well it does.

## What it will do

1. **Personal baselines.** For each person and each metric, a robust estimate of their usual level and spread over recent weeks. One odd day does not move it, and gaps, device changes and time-zone shifts are handled explicitly.
2. **Findings with evidence.** Deviations become structured findings, for example "resting heart rate 8 bpm above your 28-day baseline for 4 days in a row". Each finding lists the data points behind it. This step is deterministic code, with no model involved.
3. **Advice inside rails.** A language model writes advice from the findings only. Code checks that every sentence cites a finding, blocks diagnosis, medication and dosage, and turns red-flag patterns into a plain "talk to a doctor" message instead of advice. The red-flag and content rules live in a separate file meant for a health professional to own.
4. **Measured on synthetic people.** A seeded generator creates people with known scenarios: accumulated sleep debt, training overload, the start of an illness, travel across time zones, a device swap, days without data. Because the truth is known, the project reports detections, false alarms per person per month, detection delay, citation validity, safety-rule violations and cost.

## Status

Early development. The milestones, in order, are in [ROADMAP.md](ROADMAP.md), and released changes go in [CHANGELOG.md](CHANGELOG.md).

The layer that calls Claude is in place. It works through the API or the Claude Code CLI, and it records answers so that tests and demos run offline.

## Development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

The bar for contributions is in [CONTRIBUTING.md](CONTRIBUTING.md).

## Use it in your company

I set this up for companies as an independent consultant. Contact details are on my [GitHub profile](https://github.com/pedroarrudaa).

## License

MIT
