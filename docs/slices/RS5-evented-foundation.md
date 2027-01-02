# RS5 · The evented foundation

**Delivers:** every layer reacts only to the events of the layer below it, in order, and nothing it writes depends on
an event it has not seen. Two releases, each deployable with no visible change:

- **2.1.0 (RS5a):** the `ticks` and `fetches` topics, a hop of Sourcing's own for article reads, state topics read one
  event at a time, receivers that keep the highest counter, and the raw layer (`articles`) at `reader="http"`.
- **2.2.0 (RS5b):** the outbox, drained by ticks, and the `republish` command.

The Digest desk, and the flags `READER`, `TELLING` and `INTEREST`, arrive with the first slice that gives each of them a
second behaviour (RS7, RS9, RS8 and the interest layer): an empty service, or a flag with one value, would be deployed
and tested for nothing. The Reader's `busy` answer arrives with the browser Reader (RS9), the first Reader that can
give it.

**After:** 2.0.0 (PR #6: the contracts and the lead telling). **Before:** RS6, RS7, RS9.

## The rule every layer keeps

| Layer | Reads | Writes | Holds (its record) |
|---|---|---|---|
| Clock (Bento) | nothing | `ticks` | nothing |
| Sourcing | `ticks`, `reads`, `fetches` | `reads`, `fetches`, `items`, `articles` | sources, reads, items, each item's evidence |
| Reader | HTTP from Sourcing only | its reply | nothing |
| Digest desk (RS7) | `articles`, `ticks` | `digests` | digests it made, by chunk hash |
| Story desk | `items` (from RS7 `articles`, `digests`), `ticks` | `stories` | stories, members, ledger, gate decisions |
| Interest desk (later) | `stories`, `ticks`, its HTTP writes | `interest` | profile record, feedback, verdicts |
| Consumer API | `stories`, `interest` | HTTP only | its views |

A layer never calls another layer, never reads another's database and never assumes an order between topics: what
it needs from a topic it has not seen yet is waiting work, resumed by the event that brings it.

## The rules

**Topics (RS5a).** The clock writes to `ticks` (`clock.v2.yaml`). Article reads (`FetchDue`) go to `fetches`, read by
`sourcing-fetches-hop` in a group of its own. Old ticks and fetches left on `reads` drain through the reads hop, which
answers them as before. The README's "Layers and topics" table states each topic's writer, reader and key.

**Order (RS5a).** Every state payload carries its per-key counter (`seq`, or a story's `revision`). Receivers keep the
highest and drop the rest: the Consumer API upserts by `revision`, and the feed's validator follows it. The hops of
state topics run one event at a time (`HOP_CHECKPOINT_LIMIT: 1` with `HOP_THREADS: 1`: `stories` now, `articles` and
`digests` once they are read); the others keep 8.

**Raw layer (RS5a).** With each new evidence revision Sourcing emits `ArticleRendered` beside `ItemEvidence`, with
`seq` and `revision` the evidence revision: one passage per paragraph of the extracted text, after the page's preview
picture; a failed fetch keeps the held text and ends at the item's own address; the page's refusals are in `rules`; a
body past 240 KiB is cut between passages and marked `shortened`. Story desk keeps reading `ItemEvidence` until RS7.

**Outbox (RS5b).** A handler that has work to do later (a synthesis after its settle window, a republish) records it
in its own `outbox` table in the same transaction and answers 200. A `ticks` handler drains due outbox rows in bounded
batches and emits them, so every emitted event has a consumed cause, as the hop requires.

**Republish (RS5b).** `<service> republish --layer <topic> --since <time>` puts a layer's held records in the outbox
for a consumer that starts later than the topic's horizon (owner, 2026-12-20: Postgres is the record). A replayed
record keeps its counter, so a receiver that holds it already drops it.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | The e2e feed is unchanged by 2.1.0 | — |
| 2 | Two records of one story delivered out of order leave the higher `revision` held, and the validator changes | upsert on `version`: the quiet record is lost |
| 3 | Each new evidence revision comes with exactly one `ArticleRendered` of the same item, `seq` and `revision` | emit the article only for readable pages: the pairing check fails |
| 4 | A failed fetch's article keeps the held text, says `no-body` when nothing was ever read, and ends at the item's link | take `final_url` from nowhere: the test fails |
| 5 | A body past its bound is cut between whole passages, marked `shortened`, and the event stays under 256 KiB | cut mid-passage |
| 6 | Ticks are read from `ticks` and article reads from `fetches` in the e2e stack | write ticks to `reads`: the tap finds none on `ticks` |
| 7 | (RS5b) A republish replays every held article once, in `seq` order, through the outbox on the next ticks | emit inline: the event has no cause |
