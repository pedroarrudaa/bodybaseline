# Retention eval

- **Date:** 2026-12-11
- **Command:** bodybaseline retention-eval data/synthetic/test --keep-days 30,45,50,55,60,90,120 --out docs/results/retention-2026-12-11.md --json docs/results/retention-2026-12-11.json
- **Data:** 200 synthetic people, 180 days each, generator version 1, seed 7
- **Rules:** bodybaseline/rules/default.toml, version 2
- **Safety rules:** bodybaseline/rules/safety.toml, version 1, 4 of 4 red-flag thresholds are placeholders
- **Machine:** Apple M4 Pro, macOS-15.7.7-x86_64-i386-64bit, Python 3.12.2

For each person and day, the advice from all the data up to that day is compared with the advice from only the last N days of it, as if everything older had been pruned. A day counts only when its history is longer than N days. The advice is the same when the path is the same and, when a model is asked, the prompt is the same, so the person is shown the same thing. Days of one person are not independent, so no interval is given; the people column says how many people the differences come from.

| days kept | person-days compared | same advice | different | people with a difference | escalations lost | model calls lost | model calls added | same path, other prompt |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 | 30,000 | 25,923 (86.4%) | 4,077 (13.6%) | 186 of 200 | 31 | 1268 | 949 | 1842 |
| 45 | 27,000 | 26,386 (97.7%) | 614 (2.3%) | 96 of 200 | 0 | 26 | 35 | 553 |
| 50 | 26,000 | 25,811 (99.3%) | 189 (0.7%) | 53 of 200 | 0 | 0 | 0 | 189 |
| 55 | 25,000 | 24,973 (99.9%) | 27 (0.1%) | 11 of 200 | 0 | 0 | 0 | 27 |
| 60 | 24,000 | 23,999 (100.0%) | 1 (0.0%) | 1 of 200 | 0 | 0 | 0 | 1 |
| 90 | 18,000 | 18,000 (100.0%) | 0 (0.0%) | 0 of 200 | 0 | 0 | 0 | 0 |
| 120 | 12,000 | 12,000 (100.0%) | 0 (0.0%) | 0 of 200 | 0 | 0 | 0 | 0 |

- **Shortest limit measured with no difference:** 90 days.
- **Escalations lost** are days on which all the data gave the fixed escalation message and the shorter history did not. **Model calls lost** are days on which all the data had a recent finding to send to a model and the shorter history did not.

## Path changes

| days kept | all the data | last days only | person-days |
|---:|---|---|---:|
| 30 | escalation | model | 13 |
| 30 | escalation | no recent finding | 18 |
| 30 | model | escalation | 23 |
| 30 | model | no recent finding | 1,245 |
| 30 | no recent finding | model | 936 |
| 45 | model | no recent finding | 26 |
| 45 | no recent finding | model | 35 |
