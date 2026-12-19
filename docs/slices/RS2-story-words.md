# RS2 · A story says as much as it needs, with its picture

**Delivers:** the headline judge writes a summary as long as the story needs: an opening, then key points, every
sentence a checked line, from a much longer stretch of the lead's text. The lead carries its picture, set together
with the words. `StoryChanged` becomes `news.story.changed.v2`; v1 is retired. The feed shows the new sentences as
plain lines until RS4 draws the full entry.

**After:** RS1. **Before:** RS3 and RS4, which then run side by side. **Packages:** `contracts`, `events`,
`story_desk`, and the Consumer API's view (the one consumer of the changed event, so it changes with it).

## Owns

- `packages/contracts/src/contracts/{published,protocol,catalog}.py`, `StoryChanged` in
  `packages/contracts/src/contracts/internal/events.py` (`MAX_SUMMARY_LINES` is deleted), `packages/contracts/tests/**`
- `packages/events/**`
- `services/story_desk/**` (prompt `headline.v2.md`, revision `0003`)
- `services/consumer_api/src/consumer_api/{domain/view.py,adapters/tables.py,adapters/repositories.py,adapters/atom.py}`,
  `services/consumer_api/src/consumer_api/migrations/versions/0003_summary_shape.py`, `services/consumer_api/tests/**`
- `examples/model-stub/server.py`, `tests/typing/hard_rules.py`, `tests/test_interfaces.py`,
  `tests/e2e/test_protocol_{a,b,d,f}.py` and `tests/e2e/test_feeds.py` (the event type's name only)

## The rules

**A breaking change is a new type** (`contracts._wire.WireModel`, rule 8). `summary` changes shape and loses its
count, which a v1 receiver would refuse, so `StoryChanged` is `news.story.changed.v2`. v1 is **retired**: its events may
still be on `stories`, and every event route answers a retired type 200 with nothing emitted and nothing stored
(counted, outcome `retired`). No route decodes v1, and nothing sends it. The first-release row of v1 in
`contracts/tests/test_events.py` moves to the retired forms; v2's first form is recorded beside the others.

**The summary.** `opening`: what happened, to whom or what, and when. `key_points`: one sentence for each fact a reader
needs to retell the story without the original (figures, versions, dates, names, what changes for whom). No count is
asked of the model or held by the contract. Each sentence goes through `check_line(pruned(...))`; a refused one is left
out. With no opening sentence left, the first key point left opens. At most `MAX_SUMMARY_SENTENCES` (30) are kept,
opening first: a bound against a model that runs on, not a length. No summary (`None`) when the lead could not be read,
the judge gave no answer, the page refuses a summary, or no sentence passed. Never an empty `Summary`.

**What the headline judge reads:** the item's titles and time as the sameness judge reads them, with the page's own
text cut at `WORDS_CHARACTERS` (60,000) instead of the sameness judge's 12,000 (`WordsReading`). Without a readable
text it is given the source's excerpt for the headline, and writes no summary, as today. Prompt `headline.v2.md` (name
`headline`, version `2`) replaces v1: the headline's rules as v1's; `opening` and `key_points` as above, each sentence
under the headline's rules, saying only what the text says, both empty without a `text`.

**The words and the picture are one** (`Telling`): the headline, the summary, the lead (with `readable` and `image`)
and the lead's reading come from one revision of one item and are replaced whole, never field by field. `Telling.of`
is the one place that honours the page's refusals: no picture for `picture`, no summary for `summary`. A later picture
on the same lead changes nothing.

**Who gives a story its words** (`gives_words`): in this slice the rule of today, `item.readable and not
story.telling.lead.readable and item.item_id == story.telling.lead_item_id`. RS3 drops the last condition. At commit,
a decision that brought words is carried out only if `gives_words` still holds on the story as read in the commit's
transaction; otherwise `Stale`.

## Frozen signatures

```python
# contracts.published (Summary and Lead.image committed)
# contracts.internal.events
@final
class StoryChanged(EventPayload):
    event_type: ClassVar[EventType] = "news.story.changed.v2"
    story_id: StoryId; version: int; follows: StoryId | None = None; headline: CheckedLine
    summary: Summary | None = None        # changed: was tuple[CheckedLine, ...] (max 3)
    lead: Lead                            # its image is new
    lead_item_id: ItemId; members: tuple[Member, ...]; first_seen: Instant; last_seen: Instant
# contracts.protocol
type EventType = Literal["news.tick.v1", "news.read.due.v1", "news.fetch.due.v1", "news.item.seen.v1",
                         "news.item.evidence.v1", "news.story.changed.v2"]
type RetiredEventType = Literal["news.story.changed.v1"]
# events.intake check order: token 401; hop version 503; RETIRED type 200 `{"status":200,"emit":[]}` (not stored,
#   outcome "retired"); no route 503 unknown-type; schema 422; stored reply; handler; Unavailable 503

# story_desk.domain.headline
class HeadlineAnswer(BaseModel):          # frozen, extra="forbid"
    headline: UntrustedText
    opening: tuple[UntrustedText, ...]
    key_points: tuple[UntrustedText, ...]
@final @dataclass(frozen=True, slots=True)
class StoryWords:
    headline: CheckedLine
    summary: Summary | None
WORDS_CHARACTERS: Final = 60_000; MAX_SUMMARY_SENTENCES: Final = 30          # committed
class WordsReading: report: ReportReading; text: UntrustedText | None        # committed; write `of`
    @classmethod def of(cls, report: ReportReading, page_text: UntrustedText) -> "WordsReading"
def words_of(answer: HeadlineAnswer | None, title: UntrustedText, *, readable: bool) -> StoryWords
# story_desk.domain.telling (committed; write `of`)
class Telling: lead_item_id: ItemId; lead: Lead; reading: ReportReading; words: StoryWords
    @classmethod def of(cls, item: Member, evidence: ItemEvidence, reading: ReportReading, words: StoryWords) -> "Telling"
# story_desk.domain.story
@final @dataclass(frozen=True, slots=True)
class Story:
    story_id: StoryId; version: int; follows: StoryId | None; description: StoryDescription
    subjects: tuple[SubjectId, ...]
    telling: Telling                       # replaces lead_reading, headline, summary, lead, lead_item_id
    members: tuple[Member, ...]; first_seen: datetime; last_seen: datetime
def found(item: Member, telling: Telling, description: StoryDescription, subjects: tuple[SubjectId, ...],
          seen: datetime, follows: StoryId | None, *, held: bool, now: datetime) -> Story
    # ValueError when telling.lead_item_id != item.item_id
def joined(story: Story, item: Member, subjects: tuple[SubjectId, ...], seen: datetime, *, now: datetime) -> Story
def reread(story: Story, item: Member, subjects: tuple[SubjectId, ...], *, now: datetime) -> Story
    # `reading` and `words` removed: words change only by told_by
def told_by(story: Story, telling: Telling, *, now: datetime) -> Story
    # the telling replaced whole, a new version; ValueError when telling.lead_item_id is no member's
def gives_words(story: Story, item: Member) -> bool
def worth_telling(before: Story | None, after: Story) -> bool   # compares member ids, telling.words, telling.lead
def as_event(story: Story) -> StoryChanged
def reading_of(story: Story, names: Mapping[SubjectId, SubjectName]) -> StoryReading   # lead = telling.reading
# story_desk.ports.ReadyItem
def words_reading(self) -> WordsReading    # added: WordsReading.of(self.reading(), self.evidence.text)
# story_desk.app.words.WordsJudge
async def words(self, reading: WordsReading, *, earlier: CheckedLine | None) -> Result[StoryWords, ModelFailed]
# story_desk.app.placing: `_first_read` deleted; `_told` asks for words when `gives_words(story, _member(item))`;
#   `_carry_out`: joined or reread, then, with words, told_by(after, Telling.of(member, item.evidence,
#   decision.report, words)); found(member, Telling.of(...), ...); the finder records the lead vector with any words
# story_desk.main: prompts/headline.v2.md, PromptRef(name="headline", version="2"); headline.v1.md deleted
# story_desk.adapters.tables: HeldEvidenceRow + image: Mapped[str | None], refuses: Mapped[list[str]] (JSONB);
#   StoryRow.summary: Mapped[dict[str, Any] | None] (Summary as JSON by alias); the other columns stay
# story_desk revision 0003: held_evidence + image, refuses; stories.summary: '[]' -> NULL, a list -> {"opening": list,
#   "keyPoints": []}; nullable

# consumer_api.domain.view.ViewStory.summary: Summary | None
# consumer_api.adapters.tables.ViewStoryRow.summary: Mapped[dict[str, Any] | None]; revision 0003 as Story desk's
# consumer_api.adapters.atom._summary: one <p> per opening sentence, then per key point (RS4 replaces it)
# examples/model-stub: HeadlineAnswer -> {"headline": title_1, "opening": [first 18 words of text] or [], "key_points": []}
```

## Green when (each with the mutation a named test must catch)

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | v2's first form decodes and round-trips; a v1 event at any route answers 200 with no events and stores no reply; an unknown type still answers 503 | answer a retired type 503: the intake test fails |
| 2 | `words_of`: 12 key points and 3 opening sentences all kept (no count); a refused opening sentence left out; all opening refused promotes the first passing key point; 40 sentences keep the first 30, opening first; `readable=False` gives `summary=None` | cap the summary at 3 again: the 12-point test fails |
| 3 | `WordsReading.of` keeps a readable text's characters up to 60,000 (a 50,000-character text whole) where `ReportReading` keeps 12,000; an unreadable report keeps its excerpt | build it from `report.text`: the 50,000-character test fails |
| 4 | `Telling.of`: image from the evidence; `None` with `picture` refused; `summary` refused gives words with no summary; evidence of another item or revision raises `ValueError` | drop the revision check: the mixed-reading test fails |
| 5 | A founded story's event carries the lead's picture and the summary; the readable lead read again (new text judged the same news, new picture) changes neither words nor picture, and sends no event | let `reread` take the new revision's picture into the lead: the test fails |
| 6 | A lead read for the first time replaces headline, summary, lead (readable, picture) and lead reading at once, and the finder records its vector | apply only the words in `told_by`: the picture assertion fails |
| 7 | A decision with words whose story meanwhile got its words from another revision is `Stale` at commit | skip the commit's `gives_words` re-check: the test fails |
| 8 | Postgres: revision `0003` upgrades `stories` and `view_stories` holding 3-line and empty summaries (to an opening of those lines, and to `NULL`), and `held_evidence`; the mapped tables match the revisions | map `[]` to an empty opening: the migration test fails (an empty `Summary` cannot be read back) |
| 9 | e2e: the tracer's stories arrive as `news.story.changed.v2` with the stub's opening, and the feed shows that opening | have the stub answer `summary` in place of `opening`: the answer is malformed, no summary is written, and the feed assertion fails |

**Checks:** `uv run ruff check . && uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`,
`uv run pytest -n 4 packages/contracts packages/events services/story_desk services/consumer_api tests --ignore tests/e2e`,
and `uv run pytest tests/e2e` (Docker).
