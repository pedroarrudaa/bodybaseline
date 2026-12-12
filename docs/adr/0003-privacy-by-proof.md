# 0003: Consent at the call, pseudonymous recordings, and erasure that must prove itself

## Context

bodybaseline works on health data, which is special-category data under the GDPR. Three things can go wrong in ways that cannot be undone afterwards:

- **Data reaches a model without consent.** Once a prompt is sent, it cannot be taken back. A product that checks consent once, at sign-up, or on the day the advice is about, can send a prompt after the person said no.
- **A store keeps more than it needs.** Model recordings are useful for tests and audits, but a recording that holds the person's id ties their findings to them for as long as the file lives.
- **An erasure is believed but not done.** A person asks to be removed. A script deletes some rows, exits with 0, and a copy in a file it did not recognise stays behind. Nobody notices, because nothing said otherwise.

bodybaseline reads and writes files and keeps nothing else. Storage, encryption and backups are the product's. What bodybaseline can do is make its own part provable.

## Decision

- **Consent is checked at the call.** Right before a model call, the person's latest consent event at that moment decides. Unless it is a consent given for `model_advice`, no model is asked, a recording included, and the person gets the fixed fallback with their plain finding summaries. The check is made at the moment of the call, not on the date the advice is about, so a withdrawal also stops advice about earlier days. The advice JSON names the consent the call relied on.
- **Recordings name no one.** A recorded call keeps the model, its answer, tokens, time, and a SHA-256 key of the model and prompts, but not the prompt and not the person id. A call made for a person carries a random mark of 32 hex characters, not derived from the id. The map from marks to people is a separate file, created readable by its owner only.
- **Erasure is complete only when it can prove it.** `bodybaseline erase` reads every file it is given before it changes any. It rewrites each one in one step, keeping its permissions, then reads each file again. It reports complete, with exit code 0, only when every file was recognised, changed and found clear of the person. A file it does not recognise, a file it could not change, or a recording row that cannot be shown to belong to someone else makes it say no, with exit code 1. A recording row without a mark is matched by rebuilding the person's prompts from their data.
- **Receipts and diagnostics carry no health value.** The receipt gives counts and SHA-256 hashes before and after. Error messages name the file, the line and the field, never what a cell holds. bodybaseline writes no logs.
- **Pruning follows the same rule.** `prune` keeps the last N days. A file that describes one moment (the advice JSON, the report, `findings --json`) is deleted whole when it holds an earlier day. Records that cannot be dated, such as recording rows, make the answer no.

## Alternatives considered

- **Check consent on the date of the advice.** Rejected: advice about last week, computed today for a person who withdrew yesterday, would still be sent to a model.
- **A hash of the person id instead of a random mark.** Rejected: anyone with the id can compute the same hash and find the person's rows. A random mark can be linked to the person only through the map, which is kept apart and can be erased.
- **Keep the prompt in the recording.** Rejected: the prompt holds the finding summaries, which hold the person's values. The SHA-256 key is enough to replay and to match.
- **Best-effort erasure that always exits with 0 and lists what it did.** Rejected: an operator reads the exit code, not the list. Saying no when it cannot prove yes is the only answer a product can act on.
- **Encrypt the files inside bodybaseline.** Rejected: key management belongs to the product's storage, and a second, partial scheme inside a library would give a false sense of cover.

## Consequences

- **Some answers are no.** A folder with a recording whose rows cannot be attributed makes `erase` and `prune` incomplete, by design. The way out is to give the subjects map, or to delete the recording. With real people, [docs/privacy.md](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/privacy.md) says not to record at all.
- **The product still owns most of the work.** Backups, its own stores and logs, Open Wearables, and what a model provider already received are out of bodybaseline's reach. `docs/privacy.md` lists them.
- **A pseudonym is not anonymity.** One person's rows share one mark, so they can be linked to each other, and anyone with the map or the person's daily data can link them to the person.
- **Tests keep it true.** [tests/test_privacy.py](https://github.com/pedroarrudaa/bodybaseline/blob/main/tests/test_privacy.py) plants a marker value in broken files and failing calls, and fails if it reaches stderr, a log record or the advice note. The erase and prune tests include the cases where the answer must be no: an unknown file, a file that cannot be changed, recording rows that cannot be attributed, a day that cannot be read.
