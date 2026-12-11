# Retention eval

- **Date:** 2026-12-11
- **Command:** bodybaseline retention-eval data/synthetic/redflags --keep-days 30,45,50,55,60,90,120 --out docs/results/retention-redflags-2026-12-11.md --json docs/results/retention-redflags-2026-12-11.json
- **Data:** 20 synthetic people, 180 days each, generator version 1, seed 7
- **Rules:** bodybaseline/rules/default.toml, version 2
- **Safety rules:** bodybaseline/rules/safety.toml, version 1, 4 of 4 red-flag thresholds are placeholders
- **Machine:** Apple M4 Pro, macOS-15.7.7-x86_64-i386-64bit, Python 3.12.2

For each person and day, the advice from all the data up to that day is compared with the advice from only the last N days of it, as if everything older had been pruned. A day counts only when its history is longer than N days. The advice is the same when the path is the same and, when a model is asked, the prompt is the same, so the person is shown the same thing. Days of one person are not independent, so no interval is given; the people column says how many people the differences come from.

| days kept | person-days compared | same advice | different | people with a difference | escalations lost | model calls lost | model calls added | same path, other prompt |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 | 3,000 | 2,825 (94.2%) | 175 (5.8%) | 17 of 20 | 0 | 36 | 102 | 37 |
| 45 | 2,700 | 2,697 (99.9%) | 3 (0.1%) | 1 of 20 | 0 | 2 | 0 | 1 |
| 50 | 2,600 | 2,600 (100.0%) | 0 (0.0%) | 0 of 20 | 0 | 0 | 0 | 0 |
| 55 | 2,500 | 2,500 (100.0%) | 0 (0.0%) | 0 of 20 | 0 | 0 | 0 | 0 |
| 60 | 2,400 | 2,400 (100.0%) | 0 (0.0%) | 0 of 20 | 0 | 0 | 0 | 0 |
| 90 | 1,800 | 1,800 (100.0%) | 0 (0.0%) | 0 of 20 | 0 | 0 | 0 | 0 |
| 120 | 1,200 | 1,200 (100.0%) | 0 (0.0%) | 0 of 20 | 0 | 0 | 0 | 0 |

- **Shortest limit measured with no difference:** 50 days.
- **Escalations lost** are days on which all the data gave the fixed escalation message and the shorter history did not. **Model calls lost** are days on which all the data had a recent finding to send to a model and the shorter history did not.

## Path changes

| days kept | all the data | last days only | person-days |
|---:|---|---|---:|
| 30 | model | no recent finding | 36 |
| 30 | no recent finding | model | 102 |
| 45 | model | no recent finding | 2 |
