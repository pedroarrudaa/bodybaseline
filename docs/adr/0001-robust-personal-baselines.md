# 0001: Robust personal baselines

## Context

A finding says "this is unusual for you". That needs, for every person, metric and day, an estimate of the usual level and of how much the metric normally moves. Wearable data makes that hard in four ways:

- **Odd days.** Single odd days are common: a late party, an off-wrist reading of 0, a night the watch ran out of battery mid-sleep.
- **Missing days.** Whole days are missing.
- **New devices.** A new device measures the same body differently. HRV algorithms in particular differ between vendors.
- **Travel.** A trip across time zones changes sleep and heart rate for a few days, with no change in the person's health.

## Decision

- **Robust statistics.** The usual level is the median, and the spread is the median absolute deviation (MAD) times 1.4826, of the valid days in a 28-day calendar window before the day. The day itself is never part of its own baseline.
- **Robust units.** A day is scored as (value − median) / spread.
- **Log scale where variation is proportional.** HRV and steps are scored on a log scale, because they vary in proportion to their level.
- **Spread floor.** The spread never goes below a floor set per metric. Without it, a very steady person would be flagged for a change too small to matter.
- **Minimum history.** A baseline is trusted only after 14 valid days in the window. Before that, the day is "warming up" and cannot raise a finding.
- **Excluded days.** Implausible readings, and the first three days after a time-zone change, do not feed the baseline and cannot raise findings.
- **New device, new baseline.** A device change clears the history. The person warms up again on the new device.
- **Thresholds in the rules file.** Every number above lives in `bodybaseline/rules/default.toml`, not in code.

## Alternatives considered

- **Mean and standard deviation.** These are simpler, but one off-wrist 0 or one very bad night moves both for four weeks. That causes false alarms afterwards and missed findings during the next real change.
- **Exponentially weighted averages.** They adapt quickly and need little memory, but they are not robust to outliers without extra clipping rules, and they are harder to explain to a person ("your usual is the middle of your last four weeks" is easy to say).
- **Population reference ranges.** A single cut-off for everyone ignores that one person's normal resting heart rate is another's warning sign. This is kept as the comparison in the detection eval.
- **Freezing the baseline during a finding.** This would stop a long illness from pulling the baseline towards it. It was not chosen yet, because a frozen baseline never accepts a genuine new normal (after a training block, for example). The median already limits the pull to the share of days that are abnormal. The detection eval can test this choice later.
- **Correcting a device change instead of resetting.** Estimating the offset between devices from overlapping days would avoid the warm-up. It needs overlap data that most people do not have, so it is left for later.

## Consequences

- **Every score can be explained.** The usual level, the spread and the number of days behind it are kept with each scored day.
- **Short blind spots.** After a device change, a long gap, or at the start, no finding can be raised for up to 14 days with data. After a time-zone change, the blind spot is 3 days. These blind spots are the price of fewer false alarms, and the detection eval reports what they cost.
- **Weekly rhythm is not modelled.** Weekend sleep is longer for many people. A rule that looks for a decrease is not affected by a longer weekend, but a weekly component would sharpen the spread. Left for later.
