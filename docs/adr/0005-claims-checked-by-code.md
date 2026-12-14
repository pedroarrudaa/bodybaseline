# 0005: Claims in advice checked by code, and measured on sentences whose truth is known

## Context

[ADR 0002](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/adr/0002-advice-rails.md) removes a sentence of advice that cites no finding, cites an unknown one, or uses a number its cited findings do not contain. Those checks say a citation is valid. They do not say the sentence is true.

A sentence can cite the right finding, copy every number from it, and still be wrong:

- **Direction.** "Your resting heart rate dropped to 72 bpm against a usual 66 bpm", about a rise.
- **Levels swapped.** "At 66 bpm against a usual 72 bpm."
- **Wrong metric.** The heart rate's numbers given to heart-rate variability, or its unit.
- **Wrong status.** "This change is still going on", about a change that has ended.
- **Meaning.** A guessed cause, reassurance in new words, an instruction beyond ordinary steps, an exaggerated severity. No number is involved.

On the 2026-12-13 run of `bodybaseline claims-eval`, the old checks let 2,372 of 2,404 such mistakes through, 99 %. The model's own answers broke none of these rules in 160 sentences, so the gap had not shown up in the advice eval. It is still a gap a person would read.

## Decision

1. **Measure first.** `claims-eval` writes sentences about real findings of synthetic people:
   - true ones;
   - mistakes made from them by code;
   - mistakes written by hand;
   - with `--replay`, the sentences of recorded model answers and code-made mistakes of those.

   It reports, for the old citation check and for the whole check, the mistakes accepted and the true sentences blocked. It calls no model, so it runs offline, in tests, and again after every change to the check.
2. **Check in code what code can read.** `bodybaseline/claims.py` reads a sentence against its cited findings' summaries, the same text the model was given:
   - a number followed by a unit belongs to that unit's metric, and must be one of that metric's numbers;
   - a number after "usual" must be the usual level;
   - a word of direction beside a metric, or a number, must match the change;
   - "still going on" and "has ended" must match the finding's status.

   Directions inside a condition ("if your heart rate rises") and suggestions with no number and no reference to the usual level ("build your walking back up") are not claims and are not checked.
3. **Remove, do not repair.** A contradicted sentence is removed with the reason "contradicts the cited findings: ..." and the rest of the answer is kept, as for an unsupported sentence. If nothing is left, the person sees the fallback.
4. **Leave meaning to the next step.** A guessed cause, reassurance, an instruction or a severity is not read by this check. A second model as judge, measured on the same eval, is the next part of the milestone.

## Alternatives considered

- **A model as judge for everything.** It would read meaning too. But it is a model checking a model: it can be wrong in ways that are hard to see, it costs a call per answer, and it needs its own measurement. Code catches the mechanical mistakes exactly and for free, so the judge only has to handle what code cannot.
- **Structured claims instead of free text.** The model could return, for each sentence, the metric, direction and level it states, and code could compare those fields. That moves the problem rather than removing it: the fields can agree with the finding while the free text says something else, unless the text is rendered from the fields, which gives up the plain wording the model is there for.
- **A natural-language inference model.** It would need a new runtime dependency and a model file, and it would still need the same eval to show it works on these sentences.
- **Rewriting a wrong sentence.** Code could flip a wrong direction back. A sentence that got one claim wrong may have others wrong in ways no check reads, so it is removed.

## Consequences

- On the 2026-12-13 run (the 200-person test cohort, seed 7, 200 findings sampled with seed 1, and the 40 recorded `claude-opus-5` answers), the whole check accepted 0 of 1,387 code-made mistakes and 0 of 217 mistakes made from model sentences. It blocked none of the 1,392 true sentences and none of the 160 model sentences. [Full report](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/results/claims-2026-12-13.md).
- 768 of the 800 written mistakes still pass. The 32 removed matched the diagnosis pattern by the words "you have", not by their meaning. The README says this, next to the numbers.
- The code-made mistakes reuse the true sentences' words. A model that words a mistake differently may pass, and only 160 sentences of one model test other phrasings. The phrase lists in `claims.py` will need to grow with what new models write, and every change is measured on the same eval.
- `advice.check` takes the ids of the ongoing findings. `advise` passes them; a caller that passes nothing gets every check except the one on status.

## Update, 2026-12-14

Three changes after review, with the same outcome for every sentence of the claims eval:

- **Both directions told.** A sentence that tells a metric's change as a rise and as a fall is removed. Before, the correct direction excused the wrong one.
- **Findings in different states.** When the cited findings are one going on and one ended, a word of status is held to the finding the sentence names by a date or a metric that only that finding has. A word that names neither is left to the judge of [ADR 0006](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/adr/0006-a-judge-for-meaning.md).
- **Facts as data.** The check no longer parses the findings' summaries. Each finding carries its metrics' mean values and usual levels, the summary is written from them, and the check reads them, rounded as the summary shows them. Rewording a summary cannot change what the check accepts.
