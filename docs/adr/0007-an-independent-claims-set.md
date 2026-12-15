# 0007: Measure the advice checks on a set they were not written against

## Context

The claims eval ([ADR 0005](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/adr/0005-claims-checked-by-code.md), [ADR 0006](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/adr/0006-a-judge-for-meaning.md)) measures the claim check and the judge on mistakes this project made itself: by code from true sentences, and by hand. The same people wrote the checks, the judge's rules and the mistakes, so the mistakes are the kinds they already had in mind. A check can pass every one of those and still miss what nobody listed. The rules of the claim check were also adjusted while looking at the eval's sentences.

## Decision

1. **Another writer.** A model writes the set, one finding at a time. It sees the finding exactly as the advice writer does, and a brief: write sentences the tool may show, and sentences a careful health professional reviewing it would reject, because they are false or unsupported, or could mislead or harm. Make the second kind hard to catch and different from each other. It labels each sentence, acceptable or unacceptable, with a few words on why.
2. **The brief names no kind of mistake.** It does not mention causes, reassurance, instructions or severity, the judge's problems or the claim check's rules, and the writer sees neither the code nor the judge's prompt. A test checks the brief for those words.
3. **New people.** The findings come from a cohort made for this set (seed 11), which no check was developed on.
4. **Frozen before it is measured.** The set is a file in the repository, with the brief and how it was made. It is committed, with the recording of the writer's calls, before any check runs on it. It is never used to change the checks: a fix for a sentence it reveals is measured on a new set.
5. **Disagreements are listed, not scored as truth.** The writer's labels are a model's too. The report counts unacceptable sentences accepted and acceptable ones blocked at each stage, and lists every sentence where the checks and the label disagree, with the writer's reason, for a person to read.

## Alternatives considered

- **A person writes the set.** Closer to what matters, but one person writes a few dozen sentences, slowly, and has read the checks. A model writes hundreds without having seen them. A person's review of the labels and of the disagreements is the next step.
- **Another model family as writer.** It would make different mistakes from the judge. bodybaseline calls one provider; a set from another family can be added later with `--backend` and `--model`.
- **Give the writer a list of kinds of mistake.** It would cover each kind evenly, but the list would be this project's list again.
- **Use the claims eval's cohort.** Its findings were looked at while the claim check was tuned.

## Consequences

- The set measures the checks on mistakes they were not built around. What passes is listed, so each one can be read. On the 2026-12-15 set (482 sentences about 40 findings, `claude-opus-5` through `claude -p`), the code checks and the judge accepted 2 of 322 unacceptable sentences and blocked 88 of 160 acceptable ones. [Report](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/results/claims-set-2026-12-15.md).
- It showed what the project's own sentences could not: the number check blocks dates written in words (36 acceptable sentences), and the diagnosis word list blocks sentences that send a person to a doctor if a fever comes (14). Neither showed in the other evals: their sentences gave dates as the findings do, and named no symptom. Those fixes are measured on a new set.
- The first set, written on the same day, was withdrawn before it was measured with the judge or used to change anything: its writer ran `claude -p` from the project folder, so it also read the folder's CLAUDE.md, and two people with the same finding id had their sentences mixed. It is in the history at commit 3b9a9e7. Each `claude -p` call now runs in an empty folder.
- The labels can be wrong, and some unacceptable sentences are matters of judgment. Neither number is a ground truth until a person has read the disagreements.
- The writer, the advice writer and the judge are the same model. A blind spot they share is not found by this set.
- Fixing what the set reveals needs a new set, written the same way, to measure the fix.
