# Live updates eval

- **Date:** 2026-12-11
- **Command:** bodybaseline live-eval data/synthetic/redflags --out docs/results/live-redflags-2026-12-11.md --json docs/results/live-redflags-2026-12-11.json
- **Data:** 20 synthetic people, 180 days each, generator version 1, seed 7
- **Rules:** bodybaseline/rules/default.toml, version 2
- **Safety rules:** bodybaseline/rules/safety.toml, version 1
- **Updates:** one a day per person, each fetching the last 7 days
- **Seed:** 1
- **Machine:** Apple M4 Pro, macOS-15.7.7-x86_64-i386-64bit, Python 3.12.2

Each person gets one update a day: the rows the source holds at that moment for the last days, merged with `update`, until every value has arrived in its final form. The shares of late and revised values are assumptions of this eval, not measured on real devices.

| | on time | late and revised |
|---|---:|---:|
| how values arrive | every value on its own day, final | 20% of values 1 to 4 days late; 5% first with a provisional value within 15%, revised 1 to 2 days later |
| people, person-months | 20, 120.0 | 20, 120.0 |
| updates | 3,600 | 3,643 |
| updates that changed rows | 3,590 | 3,615 |
| model calls on every update with new rows while a model is needed | 109 (0.91 per person-month) | 106 (0.88 per person-month) |
| model calls only when the prompt changed | 19 (0.16 per person-month) | 19 (0.16 per person-month) |
| model calls saved | 82.6% | 82.1% |
| findings that appeared | 70 | 71 |
| findings moved | 0 | 2 |
| findings taken back later | 0 | 1 |
| red flags that appeared | 40 | 40 |
| red flags moved | 0 | 7 |
| red flags taken back later | 0 | 0 |
| end state equal to computing everything at once | 20 of 20 | 20 of 20 |
| time per update, median and 95th percentile | 4.4 ms, 9.3 ms | 4.5 ms, 9.4 ms |

- **Model calls only when the prompt changed** is what `update` allows: the prompt holds the findings and not the date, so while it stays the same the last answer still stands.
- **Moved** findings and red flags are the same one with another first day: a value that came late or was revised changed where it begins. **Taken back** ones were shown by an update and removed by a later one, with none of the same kind over the same days in their place. A red flag gives the fixed escalation message while it is recent.
- **Time per update** is merging the rows and computing the person once; the state the previous update left is reused as the state before.
