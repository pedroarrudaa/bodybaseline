# The number looked too good, so I tried to break it

*How I built personal baselines from wearable data, and measured them on 200 synthetic people whose truth is known.*

On 200 synthetic people, a fixed population threshold found 9 of 39 cases of training overload. Personal baselines found 30.

That gap is the reason bodybaseline exists. It is also the number I trusted least, so a good part of this article is about trying to break it.

bodybaseline is an open-source Python toolkit. It learns what is normal for each person from their wearable data, turns lasting deviations into findings backed by the data behind them, and keeps any model-written advice inside safety rules that a health professional owns. It is not a medical device: it never diagnoses, and it never names a medication or a dose.

## Collecting the data is solved. Acting on it is not.

Open-source and commercial APIs already bring dozens of devices into one format. I used [Open Wearables](https://github.com/the-momentum/open-wearables) for that and built on top of it rather than next to it.

The hard part comes after. Products built on this data tend to fail in three ways:

- **False alarms.** A resting heart rate that is high for one person is normal for another. A missing night, a new watch or a flight across time zones looks like a change when it is not.
- **Claims without evidence.** "Your recovery is poor", with no numbers to show why.
- **Unsafe advice.** Free text from a model drifts into diagnosis or reassurance it has no grounds for.

## Normal is per person

*The baseline is a person's own recent history, made robust to bad days.*

For each person, metric and day, bodybaseline takes the median and the median absolute deviation of the 28 days before. The day itself is never included. A day is then scored by how many spreads it sits from that person's usual level.

A few rules do most of the work:

- **A spread floor**, so a very steady person is not flagged for one beat.
- **14 valid days before a baseline is trusted.**
- **A new device starts a new baseline**, because devices measure differently.
- **The first three days after a time-zone change do not feed the baseline.**

A finding is a deviation that lasts: several days in a row, in the direction that matters. Each one carries every data point behind it. This step is plain code, with no model involved.

The artefact rules mattered more than I expected. On the test cohort, a new device raised a finding in its first four weeks for 5 of 49 people with the device reset, and 14 of 49 without it. Travel raised one for 0 of 64 people with the washout, and 4 of 64 without it.

## Synthetic people, because only then is the truth known

You cannot measure detection on real data without knowing when something really happened. So bodybaseline ships a seeded generator. Each synthetic person has their own usual levels, a weekly rhythm, noise that carries over from day to day, slow drift and missing nights. Scenarios are injected with a known start and end: sleep debt, training overload, the start of an illness, and three artefacts that should not raise anything (travel, a device swap, days without data).

The rules were tuned on one cohort (seed 1) and measured on another (seed 7) that tuning never saw. On those 200 people over 180 days:

- **Training overload:** 30 of 39 found with personal baselines, 9 of 39 with a population reference.
- **Illness onset:** 36 of 37 against 19 of 37.
- **Sleep debt:** 45 of 52 against 42 of 52.
- **False alarms:** 0.10 per person-month against 0.31.
- **Median delay:** 3 days against 5.

Both methods use the same thresholds and persistence rules. Only the reference for "usual" changes.

## The number looked too good, so I tried to break it

*Two controls, each asking a different question.*

**Is the matching too generous?** I scored the same findings against another person's scenarios. If findings landed inside scenarios by chance, detection would stay high. It fell to 6 to 7 % for every scenario. The numbers above come from finding the right change in the right person at the right time.

**Where does the gain come from?** I regenerated the same 200 people with one change: everyone got the same usual levels. Same noise, same rhythm, same scenarios, same missing nights. The population reference then caught up with personal baselines, and passed them: 32 of 39 training overloads, 36 of 37 illness onsets, 51 of 52 sleep debts.

So personal baselines win because people differ in their usual levels. How much people differ is an assumption of my generator (for resting heart rate, a standard deviation of 7 bpm between people), not something I measured. On real people, the gain depends on how much they really differ.

That is a smaller claim than "97 % against 51 %". It is also one I can defend.

## The model writes, code checks

*A model is only asked when there is something to say, and nothing it writes reaches a person unchecked.*

The advice step has three paths:

1. **A red flag** gives a fixed "talk to a doctor" message. No model is asked.
2. **No recent finding** gives a fixed message. No model is asked.
3. **Otherwise**, a model writes short sentences from the findings only, and each sentence must cite the findings it uses.

Code then removes any sentence that cites nothing, cites an unknown finding, or uses a number that is not in the findings it cites. Diagnosis, medication, dosage or reassurance anywhere replaces the whole answer with a plain fallback. The red-flag thresholds and forbidden patterns live in their own file, meant to be written and signed off by a health professional. In the repository every clinical threshold is a placeholder, and the tool says so.

[Image: docs/img/report-demo.png. Caption: The report for one synthetic person: the decision, the four steps behind it, and the checked advice with links to the findings it cites.]

On 20 synthetic people with a red-flag scenario, all 20 were escalated, a median of one day after it started, with no model call. On a sample of 40 answers from Claude Opus 5, all 160 sentences had valid citations and none had forbidden content.

What that does not show: it shows the model followed the prompt on these findings. It does not show that the checks catch a model that breaks the rules. Tests do that, with scripted bad answers. The checks match word lists, so a person should still read a sample after any change of model or prompt.

## Privacy you can prove

*An erasure that cannot prove itself says so.*

bodybaseline reads and writes files and keeps nothing else, so its part of privacy is small and checkable:

- **Consent is checked at the moment of the call**, not on the date the advice is about. A person who withdrew today is not sent to a model again, even for advice about last week.
- **Recordings of model calls name no one.** They carry a random mark instead of the person id, and the map from marks to people is a separate file readable only by its owner.
- **`erase` and `prune` say "complete" only when they can prove it.** A file they do not recognise, or recorded rows they cannot attribute, makes the answer no, with a non-zero exit code. The receipt carries counts and hashes, never a health value.

## Data arrives late

*Recompute the whole person, compare, and only ask a model when its prompt changed.*

Wearable data is revised: a night syncs two days later, a provider recomputes a value. On every update, bodybaseline computes the whole person again and compares before with after. That took 4.3 ms at the median, so I never needed incremental computation.

The prompt holds the findings and not the date. While the findings stay the same, the last answer still stands. On the same 200 people, with a fifth of values arriving 1 to 4 days late and some revised, asking a model on every update with new rows would have made 3,533 calls. Asking only when the prompt changed made 935. After the last late value, every person ended exactly where computing everything at once ends.

Late data has a cost a product should show: 17 findings were shown and later taken back once the late values arrived.

Building the listener for Open Wearables notifications also turned up two gaps on their side, which I reported upstream: [#2187](https://github.com/the-momentum/open-wearables/issues/2187) and [#2188](https://github.com/the-momentum/open-wearables/issues/2188).

## What remained unchecked

- **Everything here is synthetic.** The effect sizes are assumptions of the generator. The numbers show how the code behaves on that generator, not how accurate it is on real bodies.
- **The safety thresholds are placeholders** until a health professional sets them.
- **The late-data shares are assumptions too**, not measured on real devices.

## Try it

One command runs the whole thing on one synthetic person, with no network and no API key, and opens the report:

```bash
git clone https://github.com/pedroarrudaa/bodybaseline.git && cd bodybaseline
python3.12 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/bodybaseline demo
```

Code, results and the decisions behind them: https://github.com/pedroarrudaa/bodybaseline

---

*All numbers were measured on 11 December 2026 on an Apple M4 Pro with Python 3.12.2, on synthetic people made with `bodybaseline synth --people 200 --days 180 --seed 7`. The commands and full reports are in the repository.*
