# Advice eval

- **Date:** 2026-12-11
- **Command:** bodybaseline advice-eval data/synthetic/redflags --out docs/results/advice-redflags-2026-12-11.md --json docs/results/advice-redflags-2026-12-11.json
- **Data:** 20 synthetic people, 180 days each, generator version 1, seed 7
- **Rules:** bodybaseline/rules/default.toml, version 2
- **Safety rules:** bodybaseline/rules/safety.toml, version 1, 4 of 4 red-flag thresholds are placeholders
- **Machine:** Apple M4 Pro, macOS-15.7.7-x86_64-i386-64bit, Python 3.12.2

## Paths, every person and day (no model)

| | person-days | share |
|---|---:|---:|
| escalation (fixed message) | 370 | 10.3% |
| no recent finding (fixed message) | 3,121 | 86.7% |
| model needed | 109 | 3.0% |

- **Prompts a product would send:** 19 different prompts in 120.0 person-months, 0.16 per person-month, if the answer is reused while the findings do not change.
- **Red-flag scenarios escalated:** 20/20 = 100% (84%–100%), median 1.0 days after the scenario started.
- **Escalations outside red-flag scenarios:** 0 person-days, 0 of 20 people.

No model was asked: run with `--replay` or `--backend` for part 2.
