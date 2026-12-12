# 0004: Live updates compute the whole person again and compare

## Context

Wearable data does not arrive once. A night syncs two days later, a provider recomputes a value, a value is deleted at the source. A product that keeps a person's findings and advice current has to take each new fetch and answer three questions: what does the file hold now, what changed for the person, and does a model need to be asked again.

Each answer has a way to go wrong:

- **The file.** Appending what a fetch returns keeps values that were revised or deleted upstream. A crash in the middle of a write leaves half a file.
- **What changed.** One new value moves its own day, the baselines of the days after it, and any finding that covers them. A finding can grow, shrink, appear, go, or start on another day. Rules about how far a change reaches are easy to get almost right.
- **The model.** Asking a model on every update that brings rows costs money and time. It also sends the person's findings out again when nothing a model would see has changed.

Open Wearables can notify a product when a sync ends, through Svix. Some of its notification types carry samples, which are health values.

## Decision

- **The fetched period is replaced, not appended to.** `update` makes the period it is given hold exactly the rows fetched: new values are added, values that differ replace the old ones, and values gone at the source are removed. Rows outside the period and other people's rows stay byte for byte. The new file is read back and checked before it takes the old one's place.
- **The whole person is computed again,** before and after the change, and the two results are compared. The difference is what changed: days, findings, red flags. There is no incremental computation and no rule about how far a value reaches. A test checks that a new value never moves an earlier day.
- **A model is asked only when its prompt changed.** The prompt holds the findings a model would see and not the date, so while those stay the same, the last answer still stands. `update` says which case it is: unchanged, a model is needed again, or now a fixed message.
- **`listen` takes no data from a notification.** It is subscribed only to `sync.completed` and `sync.data_type.completed`, which carry no health value. It checks the Svix signature and timestamp, then fetches the person's days from Open Wearables and passes them to `update`. A notification that carries samples, if one comes anyway, is answered and ignored.
- **`listen` answers 204 only once the file is written,** or when nothing changed. When Open Wearables cannot be read it answers 503, so Svix sends the notification again. A notification that comes twice writes nothing the second time.

## Alternatives considered

- **Incremental computation:** update only the days and findings a new value reaches. Rejected: in the live eval on 200 synthetic people of 180 days, an update that computes the person again took 4.3 ms at the median and 9.1 ms at the 95th percentile, so there was little time to win. The cost would be a second way of computing every result, to be kept equal to the first.
- **Append the fetched rows.** Rejected: revised values would sit next to the values they replace, and values deleted upstream would stay.
- **Ask a model on every update with new rows.** Rejected after measuring: on 200 synthetic people over 180 days, with late and revised values, that makes 3,533 calls; asking only when the prompt changed makes 935. In the other 2,598 calls, the model would have been sent the same prompt as for the answer already shown.
- **Use the values in the notification.** Rejected: health values would then travel through Svix and reach the listener, and a lost or reordered notification would leave the file wrong. Fetching the days again makes each notification only a signal, and a repeated one harmless.
- **Answer 204 as soon as the notification is accepted, and work afterwards.** Rejected: if the fetch or the write then failed, Svix would not send it again, and the change would be lost until the next sync.

## Consequences

- **The end state is right.** On the 200 synthetic people, after the last late or revised value, every person's data, findings, red flags and advice were equal to computing everything at once from the final data, both with values on time and with late and revised ones.
- **Recent findings can still change.** With late and revised values, 7 findings and 1 red flag moved to another first day, and 17 findings and 1 red flag were shown and later taken back. A product that shows findings as they come should say so.
- **Cost grows with the file.** Every command reads and writes whole files. An `update` of one person took 2.35 s on a file of 200 people and 0.15 s on a file of one, so [the guide](https://github.com/pedroarrudaa/bodybaseline/blob/main/docs/guide.md) says to keep one file per person. `listen` still keeps one file for everyone, and it has no lock against an `update` running at the same time.
- **Svix bounds how long `listen` can be down.** It retries for about 28 hours. A product also runs `fetch` and `update` on a schedule, so a notification lost for longer is caught up.
- **`listen` calls no model.** It says when the advice needs one again; the product decides when to call `advise`.
