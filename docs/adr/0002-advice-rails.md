# 0002: Advice written by a model and checked by code

## Context

Findings are deterministic and describe the data. A person also wants to know what to do about them, in plain words, and a language model writes that well. But a model can also:

- **Diagnose.** "This could be an infection" names a cause the data cannot show.
- **Prescribe.** It may name a medicine, a supplement or a dose.
- **Reassure.** "Nothing to worry about" is a medical judgement it cannot make.
- **Invent.** It may state a number or a target ("aim for 8 hours") that is not in the person's data and was never reviewed by anyone.
- **Get it wrong at the worst moment.** A dangerous pattern needs a fixed, reviewed message. It should not depend on a model's wording.

The rules for all of this have to be owned by a health professional, not by the prompt.

## Decision

Advice takes one of four paths, tried in this order:

1. **Escalation.** If a red flag from the safety rules is present in the lookback window (14 days by default), the person sees the fixed escalation message. No model is called. A red flag that started long ago and is still present counts.
2. **No findings.** If no finding is present in the window, the person sees the fixed message for that case. No model is called.
3. **Advice.** Otherwise a model writes advice as structured output: a list of sentences, each with the ids of the findings it relies on. Code then checks the answer:
   - **Forbidden content anywhere replaces the whole answer.** The check uses the patterns for diagnosis, medication, dosage and reassurance in the safety file. A model that diagnosed in one sentence is not trusted in the others.
   - **A sentence is removed when it:**
     - cites no finding;
     - cites an id that was not given;
     - contains a number that is not in the findings it cites. Numbers are compared after removing thousands separators and leading zeros.
   - **The sentence limit.** Sentences after the limit in the safety file are removed.
4. **Fallback.** If there is no model, the call fails, the answer is not the expected JSON, or no sentence survives, the person sees the fixed fallback message and the plain finding summaries.

Other parts of the decision:

- **What the model sees.** Each recent finding's id, metrics and summary, and whether it is still ongoing. It never sees the person's id, the raw daily values or the date. Leaving the date out keeps the prompt the same for as long as the findings do not change, so a product can reuse an answer instead of calling the model every day.
- **No hindsight.** Advice for a date uses only the data up to that date.
- **A full record.** Every result keeps:
  - the findings and red flags considered;
  - the sentences shown, and the removed ones with their reasons;
  - the forbidden matches;
  - the model and its token counts.

  The report shows the removed sentences under the advice, so a reviewer can see what the checks caught.

## Alternatives considered

- **Let the model handle red flags too, with a strong prompt.** Rejected: the most important message would then depend on a model's wording, and it could not be reviewed once and trusted.
- **A second model as a judge of the first.** It may help later, as an extra check measured in the advice eval. It cannot replace deterministic checks: it has the same failure modes, and it cannot be signed off by a professional.
- **Remove only the sentence with forbidden content.** Rejected: the rest of the answer comes from the same reasoning that produced the forbidden sentence.
- **Allow general health targets (hours of sleep, steps per day).** Rejected for now. A target is a clinical choice. If a product wants targets, they belong in the safety file with a source, not in a model's answer.
- **Free text with citations in brackets.** Rejected: structured output makes every citation machine-checkable, and a reply that is not valid JSON fails safely.

## Consequences

- **The worst case is the fallback.** A person can lose good advice when one sentence trips a pattern. The fallback still shows what changed, in plain words.
- **The patterns are word lists, so they miss things.** Spelled-out numbers ("nine hours"), indirect causes ("your body may be fighting something") and new words pass the checks. The advice eval measures how often this happens. The patterns can be extended by the owner of the safety file without touching code.
- **The safety file is a dependency.** The shipped file has placeholder thresholds and no owner. The tool warns about it, and it is not for use with real people until a health professional signs it.
- **Model behaviour can change with the model.** Every recorded answer names its model. The advice eval reruns on recorded answers, so a change of model shows up as a change in measured numbers, not as a surprise.
