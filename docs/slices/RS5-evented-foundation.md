# RS5 · The evented foundation

**Delivers:** every layer reacts only to the events of the layer below it, in order, and nothing it writes depends on
an event it has not seen. The outbox, ordered state, the `ticks` and `fetches` topics, the Digest desk as an empty
service, the raw layer at `reader="http"`, and the flags `READER=http|browser`, `TELLING=lead|synthetic` and
`INTEREST=off|on`, all set to today's behaviour. Release 2.1.0: deployable with no visible change.

**After:** 2.0.0 (PR #6: the contracts and the lead telling). **Before:** RS6, RS7, RS9. **Packages:** all (the
tracer exception).

## The rule every layer keeps

| Layer | Reads | Writes | Holds (its record) |
|---|---|---|---|
| Clock (Bento) | nothing | `ticks` | nothing |
| Sourcing | `ticks`, `reads`, `fetches` | `reads`, `fetches`, `items`, `articles` | sources, reads, items, each item's held article |
| Reader | HTTP from Sourcing only | its reply | nothing |
| Digest desk | `articles`, `ticks` | `digests` | digests it made, by chunk hash |
| Story desk | `items`, `articles`, `digests`, `ticks` | `stories` | stories, members, ledger, gate decisions |
| Interest desk (later) | `stories`, `ticks`, its HTTP writes | `interest` | profile record, feedback, verdicts |
| Consumer API | `stories`, `interest` | HTTP only | its views |

A layer never calls another layer, never reads another's database and never assumes an order between topics: what
it needs from a topic it has not seen yet is waiting work, resumed by the event that brings it.

## The rules

**Outbox.** A handler that has work to do later (a read, a synthesis after its settle window, a republish) records it
in its own `outbox` table in the same transaction and answers 200. A `ticks` handler drains due outbox rows in bounded
batches and emits them: so every emitted event has a consumed cause, as the hop requires.

**Order.** Every state payload carries its per-key counter (`seq`, or a story's `revision`). Receivers keep the
highest and drop the rest (`upsert_if_newer` on that counter). The hops of `articles`, `digests` and `stories` run
one event per partition at a time (`checkpoint_limit: 1`); the others keep 8.

**No model or page work inside a hop request.** A handler records due work and returns; ticks drain it with at most
one outside call per handled event. Sourcing's article reads move to `fetches`, with their own consumer group; the
Reader may answer `busy`, which parks the item without counting an attempt.

**Raw layer at `reader="http"`.** Sourcing emits `ArticleRendered` (one passage per paragraph, `og:image` the only
picture) beside `ItemEvidence`; Story desk reads either, converting `ItemEvidence`, so a rolling deploy loses nothing.
At cutover Sourcing republishes its held articles through the outbox, flagged so no story re-versions.

**Republish.** `<service> republish --layer <topic> --since <time>` replays a layer from the service's database for a
consumer that starts later than the topic's horizon (owner, 2026-12-20: Postgres is the record).

**Topics.** `topics.sh`, `compose.yaml` and the README state each topic's retention and size, as iac sizes them;
compose matches production (`compact,delete`).

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | With TELLING=lead and READER=http, the e2e feed is byte-for-byte as in 2.0.0 | — |
| 2 | Two records of one key delivered out of order leave the higher `seq` held, in every receiver | upsert on arrival order: the test fails |
| 3 | A settle-window synthesis due in the outbox is emitted on the next tick, never inside the event that recorded it | emit inline: the hop test sees an emit with no cause |
| 4 | A Reader answering `busy` parks the item, counts no attempt, and the next tick retries it | count `busy` as an attempt: the item is given up |
| 5 | A slow page on `fetches` never delays the next source's read on `reads` | share one topic: the read waits |
| 6 | `republish --layer articles` replays every held article once, in `seq` order, and no story re-versions | — |
| 7 | Each layer's tests start it with only its input topics: a test fails if it reaches another's database | — |
