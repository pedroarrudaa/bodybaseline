# Personal Baselines, Measured

*How I built an open-source engine that learns what is normal for each person from wearable data, and how I tried to break its best number*

_In this post, I'll walk through bodybaseline, an open-source toolkit I built for products that work with wearable data. It is not a medical device: it never diagnoses, and it never names a medication or a dose._

On 200 synthetic people, a fixed population threshold caught 9 of 39 cases of training overload. Personal baselines caught 30.

That gap is the headline result of bodybaseline. It is also the number I trusted least.

bodybaseline learns what is normal for each person, turns lasting deviations into findings backed by the data behind them, and keeps any model-written advice inside safety rules that a health professional owns. Everything is measured on synthetic people whose truth is known.

In this post, I'll walk through how it works, the two controls that changed what I claim, how a model writes advice without being trusted, and what remains unchecked.

## Collecting wearable data is solved. Acting on it is not.

Open-source and commercial APIs already bring dozens of devices into one format. I used [Open Wearables](https://github.com/the-momentum/open-wearables) for that and built on top of it.

The hard part comes after. Products built on this data tend to fail in three ways:

- **False alarms.** A resting heart rate that is high for one person is normal for another. A missing night, a new watch or a flight across time zones looks like a change when it is not.
- **Claims without evidence.** "Your recovery is poor", with no numbers to show why.
- **Unsafe advice.** Free text from a model drifts into diagnosis or reassurance it has no grounds for.

So I built a pipeline where each step has one job, and only one step involves a model.

[Image: docs/posts/img/how-it-works.png. Caption: Data becomes a personal baseline, then findings with their evidence. A model writes only from those findings, and code checks every sentence. A red flag skips the model.]

## Normal is per person

For each person, metric and day, bodybaseline takes the median and the median absolute deviation of the 28 days before. The day itself never counts. A day is then scored by how many spreads it sits from that person's usual level.

For the demo person, a resting heart rate of 73 bpm during a synthetic illness sat 2.4 spreads above their usual 66 bpm. For someone whose usual level is 73, the same reading is an ordinary day.

Four rules do most of the work.

**#1 A spread floor.** A very steady person is not flagged for a change of one beat.

**#2 Fourteen valid days before a baseline is trusted.** Before that, a day cannot raise anything.

**#3 A new device starts a new baseline.** Devices measure differently.

**#4 Travel gets a washout.** The first three days after a time-zone change do not feed the baseline.

A finding is a deviation that lasts: several days in a row, in the direction that matters. Each one carries every data point behind it. This step is plain code, with no model involved.

The last two rules matter more than they look. A new device raised a finding in its first four weeks for 5 of 49 people with the device reset, and for 14 of 49 without it. Travel raised one for 0 of 64 people with the washout, and for 4 of 64 without it.

## I measure it on people whose truth is known

You cannot measure detection on real data without knowing when something actually happened. So bodybaseline ships a seeded generator.

Each synthetic person has their own usual levels, a weekly rhythm, noise that carries over from day to day, slow drift and missing nights. Scenarios go in with a known start and end: sleep debt, training overload and the start of an illness, which should be found, and travel, a device swap and days without data, which should not.

I tuned the rules on one cohort and measured them on another that tuning never saw. On those 200 people over 180 days, personal baselines against one population threshold:

- **Training overload:** 30 of 39 found, against 9 of 39.
- **Illness onset:** 36 of 37, against 19 of 37.
- **Sleep debt:** 45 of 52, against 42 of 52.
- **False alarms:** 0.10 per person-month, against 0.31.

Both methods use the same thresholds and persistence rules. Only the reference for "usual" changes.

## The number looked too good, so I tried to break it

Thirty against nine is the kind of result that usually means a bug. So I ran two controls.

**#1 Score against someone else's scenarios.** I matched each person's findings against another person's scenarios. If findings landed inside scenarios by chance, detection would stay high. It fell to 6 to 7 % for every scenario. The results come from finding the right change in the right person at the right time.

**#2 Give everyone the same usual levels.** I regenerated the same 200 people with one change: everyone got the same usual levels. Same noise, same rhythm, same scenarios, same missing nights. The population threshold caught up and passed personal baselines: 32 of 39 training overloads, 36 of 37 illness onsets, 51 of 52 sleep debts.

[Image: docs/posts/img/detection.png. Caption: Scenarios found on 200 synthetic people. Left, each person has their own usual levels. Right, the same people with the same usual levels for everyone.]

So personal baselines win because people differ. How much people differ is an assumption of my generator (for resting heart rate, a standard deviation of 7 bpm between people), not something I measured. On real people, the gain depends on how much they really differ.

That is a smaller claim than "30 against 9". It is also one I can defend.

## A model writes the advice. Code decides what reaches a person.

Advice takes one of three paths:

1. **A red flag** gives a fixed "talk to a doctor" message. No model is asked.
2. **No recent finding** gives a fixed message. No model is asked.
3. **Otherwise**, a model writes short sentences from the findings only, and each sentence must cite the findings it uses.

Code then removes any sentence that cites nothing, cites an unknown finding, or uses a number that is not in the findings it cites. Diagnosis, medication, dosage or reassurance anywhere replaces the whole answer with a plain fallback.

The red-flag thresholds and forbidden patterns live in their own file, meant to be set and signed off by a health professional. In the repository, every clinical threshold is a placeholder, and the tool says so.

[Image: docs/img/report-demo.png. Caption: The report for one synthetic person: the decision, the four steps behind it, and the checked advice with links to the findings it cites.]

On 20 synthetic people with a red-flag scenario, all 20 were escalated, a median of one day after it started, with no model call. In a sample of 40 answers from Claude Opus 5, all 160 sentences had valid citations and none had forbidden content.

What that does not show: the model followed the prompt on these findings, but that says nothing about whether the checks catch a model that breaks the rules. Tests do that, with scripted bad answers. The checks match word lists, so a person should still read a sample after any change of model or prompt.

## Privacy that has to prove itself

bodybaseline reads and writes files and keeps nothing else, so its part of privacy is small enough to check.

- **Consent is checked at the moment of the call**, not on the date the advice is about. A person who withdrew today is not sent to a model again, even for advice about last week.
- **Recordings of model calls name no one.** They carry a random mark instead of the person id, and the map from marks to people is a separate file only its owner can read.
- **Erasure says "complete" only when it can prove it.** A file it does not recognise, or recorded rows it cannot attribute, makes the answer no.

[Image: docs/posts/img/privacy.png. Caption: erase reads every file before it changes any, reads them again afterwards, and says complete only when it can prove it.]

## Late data, without asking a model every time

Wearable data is revised: a night syncs two days later, a provider recomputes a value. On every update, bodybaseline computes the whole person again and compares the result before with the result after. That took 4.3 ms at the median, so I never needed incremental computation.

The prompt holds the findings but not the date. While the findings stay the same, the last answer still stands.

[Image: docs/posts/img/live-updates.png. Caption: Each update recomputes the person and compares. A model is asked only when what it would see has changed.]

On the same 200 people, with a fifth of values arriving 1 to 4 days late and some revised, asking a model on every update with new rows would have made 3,533 calls. Asking only when the prompt changed made 935. After the last late value, every person ended exactly where computing everything at once ends.

Late data has a cost a product should show: 17 findings were shown and later taken back once the late values arrived.

Building the listener for Open Wearables notifications also turned up two gaps on their side, which I reported upstream: [#2187](https://github.com/the-momentum/open-wearables/issues/2187) and [#2188](https://github.com/the-momentum/open-wearables/issues/2188).

## What remained unchecked

- **Everything here is synthetic.** The effect sizes are assumptions of the generator. The numbers show how the code behaves on that generator, not how accurate it is on real bodies.
- **The safety thresholds are placeholders** until a health professional sets them.
- **The late-data shares are assumptions too**, not measured on real devices.

## How to start

Start with the demo. Once it is installed, one command runs everything on one synthetic person, with no network and no API key, and opens the report:

```bash
git clone https://github.com/pedroarrudaa/bodybaseline.git && cd bodybaseline
python3.12 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/bodybaseline demo
```

Code, results and the decisions behind them: https://github.com/pedroarrudaa/bodybaseline

---

*All numbers were measured on 11 December 2026 on an Apple M4 Pro with Python 3.12.2, on synthetic people made with `bodybaseline synth --people 200 --days 180 --seed 7`. The commands and full reports are in the repository.*
