# RS8 · The synthetic story and when it changes

**Delivers:** a story is synthesized from all its members' digests, with every distinct picture of all of them, and
gets a new version only when a member adds a fact, corrects or contradicts one, or shows a new picture. A member that
repeats what is known joins quietly. A merged story leaves `StoryGone`.

**After:** RS7. **Beside:** RS9, if it is still open. **Packages:** `story_desk` (and `Lead.image`'s deletion in `contracts`, with the
lead-only `Telling`).

## Owns

`services/story_desk/src/story_desk/{domain/synthesis.py,domain/gate.py,domain/pictures.py,app/telling.py,prompts/synthesis.v1.md,prompts/editor.v1.md}`,
their tests, the graded and red-team sets for synthesis; `Lead.image` and `story_desk.domain.telling` go.

## The rules

**The gate**, on each new digest of a member, in order:

1. Pictures (no model): a picture whose fingerprint is more than 6 bits (placeholder) from every story picture is new.
2. Facts (embeddings): each fact's nearest story fact by cosine similarity: at least 0.92 known, below 0.80 new,
   between unsure (placeholders). For a revised member, a fact that is gone and was the only backing of a key point is a
   possible retraction.
3. Editor (one tool-less call, prompt `editor.v1.md`), only when step 2 found new, unsure or retracted facts: answers
   `none`, `adds`, `corrects` or `contradicts`.

Nothing new: the member joins `members` and the event is sent again with the same `version` and `told_at` (owner,
2026-12-19: "Quietly"). Only a new picture: a new version with the words unchanged. Otherwise: synthesis.

**Synthesis** (tool-less, prompt `synthesis.v1.md`) reads every member's digest and the current story, and writes the
headline, the opening and the key points, each key point naming the members whose facts back it; disagreeing members
are named with what each says. It is told to keep every sentence still true word for word. **The backing check:** a
key point whose named members hold no fact within 0.80 of it is dropped. The first telling of a story is immediate;
later ones wait out a settle window (placeholder 10 minutes, on the clock's ticks) and are told once.

**Pictures:** every member's pictures, `max-image-preview:none` members and 1×1 pictures left out, folded by
fingerprint (else by normalised address); the shown instance is the largest; order by carriers, then first appearance.

**The lead** stays the first readable member (RS3): it is the link the entry shows, no longer the source of the words.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fourth member repeating known facts sends the story again with the same version and `told_at`, and one more member | bump the version on any member: the test fails |
| 2 | A member with a new casualty figure makes a new version whose key point names it | skip step 2: no new version |
| 3 | Two members disagreeing on a figure give one key point naming both, with `disputed_by` set | — |
| 4 | A key point the synthesis backs with a member that holds no such fact is dropped | skip the backing check: the test fails |
| 5 | Two members sharing an agency photograph give one story picture with two carriers | fold by address only: two pictures |
| 6 | Three digests in two minutes make one synthesis after the window | — |
| 7 | A merge sends `StoryGone` with `into` for the merged story | — |
