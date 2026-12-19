# RS9 · The entry tells the synthetic story; the docs

**Delivers:** the Atom entry shows every story picture with its carriers' captions and credits as the publishers'
words, and which publishers back each key point; the entry's `updated` is `told_at`, so a quiet member changes nothing
a reader sees as new. The README documents the layers.

**After:** RS5. **Beside:** RS6, RS7, RS8. **Packages:** `consumer_api`, docs.

## Owns

`services/consumer_api/**`, `README.md`, `docs/slices/README.md`.

## The rules

**A quiet member** (same `version`, more `members`) updates "also reported by" in place: the entry's `<updated>` stays
`told_at`, and the feed document changes only in that entry's report list. A `StoryGone` drops the story from the feed.

**Pictures:** every `StoryChanged.pictures` entry in order, as `<figure>` with `<img src referrerpolicy="no-referrer"
alt>` and a `<figcaption>` holding each carrier's caption and credit, prefixed with its publisher, all escaped.

**Key points:** each followed by its backing publishers, small; a disputed point names both sides (its line already
does).

**The README:** a "Layers and retention" section (each topic, its key, what it holds, compacted or not), the raw-layer
notice (outside content; honour the rules; may be shortened; holds tracking pixels), and the Reader's needs (memory,
a sandbox, an egress rule).

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | Same version with one more member: `<updated>` unchanged, the new publisher listed | take `updated` from the event time: the test fails |
| 2 | A picture with two carriers shows both captions, each with its publisher | — |
| 3 | A caption with markup is shown escaped | drop the escape: the test fails |
| 4 | `StoryGone` removes the entry | — |
