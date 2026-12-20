# RS8 · The synthetic story, its gate, and merges

**Delivers:** with TELLING=synthetic, a story is told from every member's verified facts, changes only when the gate
finds something new, and two stories found to be the same news merge at once. Release 2.5.0.

**After:** RS6, RS7. **Packages:** `story_desk`.

## The rules

**The ledger.** Story desk clusters its members' facts (`fact_cluster`), each with its support: corroborated,
single-source, disputed or superseded. Facts are compared with each cluster's canonical line, after a contrast check
(numbers, dates, negation, named entities) that keeps "12 dead" and "14 dead" apart. A time model separates kinds of
change: same publisher and newer is a correction; different publishers within 2 hours is a dispute; a cumulative
measure later and higher is an update.

**The gate**, memoised per story, member, digest revision and ledger revision (`gate_decisions`): removals and
withdrawals; pictures; facts; a drift backstop (5 untold new facts get one editor review); the editor (`none`,
`adds`, `corrects`, `contradicts`, `retracts`). `none` is a quiet join (RS6).

**Synthesis** edits the story through operations on key-point ids (keep, add, rewrite, drop), and every sentence, the
headline included, cites ledger facts. A key point whose cites do not support it is dropped.

**When to tell.** The first telling waits up to 3 minutes for the founder's digest; later ones at the earlier of 10
minutes after the last change and 30 minutes after the first pending one. Retractions, contradictions and merges skip
the window.

**Merges** (owner, 2026-12-20: core; "merged as soon as they are determined to be similar enough"). One live story per
member. Two stories are the same news when placement answers Same for an item of each, or when their ledgers overlap
past a threshold. The survivor is the older story (then the lower id); it takes the other's members and ledger and is
told again at once; the other gets `StoryGone{into}`. Every downstream layer reacts to those two events alone.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fourth member repeating known facts: same `version`, one more member | bump `version` on any member |
| 2 | 12 dead then 14 dead from another publisher: a disputed key point naming both | skip the contrast check |
| 3 | 12, 13, 14 arriving one by one: the backstop tells the change | no backstop |
| 4 | A withdrawn member that alone backed a key point: the point is retracted | ignore `state` |
| 5 | Two stories gaining a shared member merge within one event: `StoryGone{into}` and the survivor's new version | merge on the next tick |
| 6 | Replaying the same events gives the same versions | no memo |
