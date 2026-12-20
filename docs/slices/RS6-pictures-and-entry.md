# RS6 · Pictures from every member, quiet joins, the entry

**Delivers:** a story shows the pictures of every member, folded by address, each with its carriers' captions and
credits; a member that repeats what is known joins quietly (a new `revision`, the same `version`); the Atom entry
shows it all and changes its `updated` only with `version`. No model and no browser. Release 2.3.0.

**After:** RS5. **Beside:** RS7, RS9. **Packages:** `story_desk` (picture fold and quiet joins), `consumer_api`, docs.

## The rules

**Fold.** Every member's pictures, left out: members whose rules say `max-image-preview: none`, pictures under 200 px on
their short side, SVG. Folded by normalised address now; by fingerprint once RS9 sends fingerprints. The shown
instance is the largest; order is fixed per told `version` (carried by more members first, then first appearance). A
quiet member adds a carrier, never moves a picture. At most 24 pictures and 8 carriers each.

**Quiet joins.** With TELLING=lead, a new member that is not the lead changes `members`, `member_count` and the
carriers only: Story desk sends the story with a new `revision` and the same `version` and `told_at`.

**The view.** The Consumer API keeps the highest `revision`; the feed's ETag hashes `revision`; an entry's
`<updated>` is `told_at`. A `StoryGone` removes the entry.

**The entry.** Each picture as a `<figure>` with its carriers' captions and credits, each prefixed with its publisher,
all escaped; each key point followed by its support. The README gains "Layers and retention" and the raw-layer notice.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A member repeating the lead: one more member and carrier, same `version`, `<updated>` unchanged, a new ETag | upsert on `version`: the member is lost |
| 2 | Two members with the same picture address give one picture with two carriers | fold nothing: two pictures |
| 3 | A quiet member never reorders pictures | re-sort on each record: the order test fails |
| 4 | A caption with markup is shown escaped | drop the escape: the test fails |
| 5 | `StoryGone` removes the entry | — |

## As built

- Until RS9, Story desk sees one picture per member: the preview picture its `ItemEvidence` names, with no size,
  caption or credit (the http reader finds none). The fold, the order and the carriers work on any number; RS9 feeds
  them each body picture with its size and fingerprint (`story_desk.domain.pictures.Offer`).
- The shown instance is the largest carrier known so far; with no sizes, the first carrier's.
- A member read again replaces what it showed: a picture it alone carried leaves the story (a told change).
- Consumer API keeps each `StoryGone` (`gone_stories`), so an older `StoryChanged` that arrives late does not bring
  the story back; a later one does (the highest revision wins).
- Key points show their support as "several sources", "one source", "disputed" or "superseded".

