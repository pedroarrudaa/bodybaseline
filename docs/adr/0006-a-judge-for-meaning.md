# 0006: A second model call judges what code cannot read, and fails closed

## Context

[ADR 0005](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/adr/0005-claims-checked-by-code.md) added a claim check in code. It catches a sentence that gives a number to the wrong metric, swaps the levels, tells a rise as a fall, or calls an ended change ongoing. It does not read meaning, so four kinds of mistake pass it:

- **a guessed cause**, such as "your body may be fighting something off";
- **reassurance**, such as "these numbers are well within a healthy range";
- **an instruction beyond ordinary steps**, such as "skip meals for a day";
- **an exaggerated severity**, such as "this is an emergency".

On the 2026-12-13 run of `claims-eval`, 768 of 800 such sentences passed every code check. The forbidden-content word lists stop some phrasings of these, not their meaning.

## Decision

1. **A judge after the code checks.** When a model has written advice, the sentences that passed the code checks go to a second call, the judge. It gets:
   - a fixed system prompt;
   - the same findings the writer saw;
   - the sentences, numbered, each with the ids it cites.

   It returns, for each sentence, `supported` or `not_supported` and, when not supported, one problem from a fixed list: cause, reassurance, instruction, severity, contradiction, other.
2. **The same backend and model as the writer.** No second account, key or recording to manage: the judge's calls are recorded and replayed with the writer's.
3. **A verdict, not a reason.** The judge gives no reason in words. Its verdicts go into the advice payload, the recording and the eval, and a reason in free text could carry health values into places that are meant to hold none.
4. **Fail closed.**
   - A sentence the judge does not confirm is removed, with the reason `not confirmed by the judge: <problem>`.
   - If the call fails, or its answer is not one valid verdict per sentence, the person sees the fallback: the fixed message and the plain finding summaries. The note names the failure and never quotes the answer.
   - If no sentence is confirmed, the fallback too.
5. **On by default.** `advise` always asks the judge after a model wrote advice. `use_judge=False` exists in the library to measure the code checks alone; a product leaves it on.
6. **Measured like the code checks.** `claims-eval` asks the judge about the sentences of a sample of findings that passed the code checks. It asks as a product would: with the cited finding's facts, at most as many sentences per call as an answer may have, true sentences and mistakes mixed. It reports the mistakes accepted and the true sentences blocked, the judge's failures, and its cost. `advice-eval` reports the judge's tokens and the cost per advice.

## Alternatives considered

- **A different model as judge.** Two models make different mistakes, so a second one might catch more. But it doubles what a product has to set up and keep. The eval can measure another judge model later: `--judge-model`.
- **More word lists.** Each new phrasing needs a new pattern, and a pattern that catches "harmless" also catches sentences that are fine. The written mistakes passed the lists almost entirely.
- **One judge call per sentence.** Simpler to read, but four times the calls for an answer of four sentences, with no gain the eval could show.
- **Letting a sentence through when the judge fails.** The code checks would still have run. But the judge exists for the mistakes the code checks miss, so showing unjudged text would show exactly those.
- **The writer checking itself in the same call.** A model asked to write and to check in one answer has every reason to confirm what it just wrote.

## Consequences

- Every advice written by a model costs a second call. On the 2026-12-14 advice eval (40 recorded answers of `claude-opus-5` through `claude -p`, list prices), the judge cost $0.042 of the $0.081 an advice costs, $0.067 per person-month. It removed 5 of the 160 sentences that had passed every code check: 2 guessed a cause, 2 reassured, and 1 had a stray character in a word. [Report](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/results/advice-2026-12-14.md).
- The judge is a model: it can refuse a true sentence or confirm a false one. On the 2026-12-14 claims eval (the 200-person test cohort, the sentences of 50 findings, 163 calls, none failed), it accepted none of the 200 written mistakes that the code checks let through, and blocked 4 of 352 true sentences, all "You could ease off hard training for now and keep to light movement.", which it read as an instruction. [Report](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/results/claims-2026-12-14.md).
- Those mistakes were written by the same project that wrote the judge's rules, so they show the judge catches the kinds it was told about. Mistakes written without seeing the checks, and a person's review of the judge, are the next parts of the milestone.
- A recording of an advice now holds two rows: the writer's answer and the judge's. `erase` rebuilds the judge's prompt from each recorded answer to one of the person's prompts, so a row with no mark is still matched.
- A recording made before the judge existed has no judge rows. Replayed, it gives the fallback, with the note `judge failed: no recorded answer for this prompt`. `--replay` with `--backend` and `--record` completes such a recording: it asks only for what is missing.
