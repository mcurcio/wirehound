# S2 · Meaning: Story desk places items by what they say

**Delivers:** one story per piece of news, however many sources carry it. A near-duplicate joins its story, a
development founds a story that says what is new, and a page that changed for good founds one too. Each story gets a
headline and, when its page could be read, a summary of one to three lines. The feed shows all of it. One command
measures how often the judgement is wrong. `LinkPlacer` is deleted; there is no link-only mode afterwards.

**After:** S1. **Beside:** S3, R1, D1 (disjoint files).

## Owns

- `packages/models/**`, `packages/observability/**`, `packages/checked_line/**`
- `packages/persistence/**` (the waiting-work part)
- `services/story_desk/**`, `services/consumer_api/**`
- `src/launcher/**`, `tests/test_launcher.py`, `tests/typing/hard_rules.py`
- `compose.yaml`, `examples/model-stub/**`, `tests/e2e/compose.yaml`, `tests/e2e/test_protocol_d.py`
- every `pyproject.toml`, and `uv.lock`: this is the only slice that changes dependencies

Must not touch: `packages/contracts/**` (what this slice needs of it is there), `services/{sourcing,fetcher}/**`,
`tests/e2e/{conftest,web}.py`, `examples/sources.yaml` (S3's).

## Dependencies

| Package | Gets | Loses |
|---|---|---|
| `checked_line` | `emoji`, `regex` (what may not be seen is pruned with them) | |
| `models` | `langfuse` (its drop-in for the OpenAI client) | `observability` |
| `observability` | | `langfuse`, `checked-line` |

Pinned exactly, like the others. The import rules in the root `pyproject.toml` that name `observability.port` and
`observability.langfuse` change with them.

## The rules

**Which text it is.** `identity.text_arrival(member, evidence, told_apart=...)` decides, for an item a story holds, with
`told_apart` from `versions.told_apart(near.versions, evidence)`:

| Answer | What happens |
|---|---|
| `held` | nothing |
| `first-text` | the same story improves: headline, summary and `lead.readable` are written from the text. No judge is asked whether it is news |
| `another-text` | it is judged like a new item's, with the holding story always among the offered ones. Also when only a title a source gives is new, when one changed before or with the item's first text, and when that text is another version's than the story |

**Two versions are never one story.** Plain code, whatever a model says: `versions.told_apart`. It covers only what
cannot be anything but a version: three or more numbers joined by dots, or a `v` directly before two or more, each with
the suffix joined to it (`3.15.0rc2`, `1.1.1w`), compared exactly. Titles are compared one by one, the page's and
each source's, so a story keeps the versions of each title in it apart (`Story.versions`, `titles_of`). They are the
story's own and written with its members: a story without a vector is still told apart.

- An arriving item is told apart when a title of it names versions that no title of the story does, and shares none with
  one of them. One title of the story about another version is enough.
- To a story of others, the newest titles that name a version speak for the item. An older one lags behind: the page its
  source has moved on from, or a source that no longer lists the address.
- To the story that holds the item, every title newer than the revision it holds speaks, not only the newest: a revision
  that was never handled can have brought the news.
- So an item is never told apart from the story it is in, whatever its own titles say, until a title names a version
  that is new to that story.

**What is told apart goes by the title that tells it.** That title comes first for both judges and is the one a headline
is made from without one; also when an older title was edited since (the two sequences of green-when 3). Told apart from
the story that holds it, else from the story it follows. Of several such titles the newest. Every other item goes by its
newest title.

A story told apart can be followed, never joined: an answer `Same` naming one is taken as `Development` of it.

Every other number is the judge's: `Python 3.14` and `3.15`, `Firefox 145` and `146`, a magnitude, a score, a price. So
is a version that other letters run into (`go1.24.1`, `n7.1.1`) and a suffix after a space (`10.11.0 RC8`). The
same-story prompt says that another release of a program is a development, and gets every title, the one the item goes
by first, then the newest first (`titles.titles_since`): an address renamed over an unchanged page brings a text that
does not mention what is new.

That takes away one answer and no question. Another text told apart from the story that holds its address still goes
through `nearest` and the judge: another source may have told the new version already, and then the text joins that
story. Only when the answer is `New` does it found a story that follows the holder.

**An item without a text is judged by its title and its source's excerpt** (`ItemSeen.excerpt`): both are embedded, and
both are the judge's data. The excerpt is the one that came with the title the item goes by, or else with the newest
source title (`source_titles[0]`): of the sightings by that title's source that show it, the latest read's. An excerpt
from before a renaming tells of the last release. It still gets no summary.

**What a reader cannot see, a model does not get.** Titles, texts and excerpts are pruned like a headline before they
are cut to length and sent: an instruction can be spelled in invisible characters. A title or text of nothing else says
nothing.

**Ready** (`HeldItemRepository.ready`) comes to mean: a sighting and evidence are held, and the newest evidence is in no
story. So another text of a placed item is ready like a new item's, waits through an outage like one, and is resumed
like one. Today's `ready` answers `None` as soon as the item has a story, and `_resume` would then drop the text.

**What an answer does.** For another text of a held address, "same" with the holding story moves the member's revision,
and nothing else when the story had a text of it. When it had none and this one is readable, the story improves as with
a `first-text`: the title was edited while the page became readable, and the summary is not lost for it. Every title
that comes into a story, by a join or a newer text, adds its versions to the story.

| Answer | Story |
|---|---|
| `Same(s)` | the item joins `s`; its headline, summary and lead stay |
| `Development(s)` | a new story that follows `s`; the headline call gets `s`'s headline and has to say what is new |
| `New` | a new story; for another text of a held address it follows the story that held it |

**One event, at most one item judged**, in `prepare`, with no transaction open: the event's own item when it needs a
judgement, else the one that has waited longest since it was last tried.

**What counts as an attempt.**

| Failure | Attempt? | Then |
|---|---|---|
| `unavailable` | no, however often | `park`; it goes to the back of the line |
| `unanswered` | when the models have placed another item since this one was last tried | `failed`, else `park` |
| `malformed`, `refused`, `NotOffered` | yes | `failed`; at the bound the item founds a story of its own, headed by its title. A mere first text stays in its story, which keeps its words |

`refused` is the model declining. `malformed` is a reply that is not what was asked for. `unavailable` is the endpoint
saying that it answers nobody now: a wrong key or model name, a limit reached, out of service (401, 404, 429, 503).
Everything else is `unanswered`: no answer in time, no connection, a proxy's page in place of a reply, any other status.
It can be the endpoint's fault or the text's, and the failure does not say which. A text can keep a model busy past the
time limit; a 400 is the answer to a text that is too long, and some proxies' answer to a wrong model name or a spent
budget. So others decide: while nobody is answered it is an outage. `ModelAnswers` keeps when the models last placed an
item (`model_answers`, one record), because several pods place items.

One call is one request: the client itself never repeats it. It sends no limit on the length of an answer, because the
endpoints do not agree on its name and some refuse the one they do not know; the time limit ends an endless answer.

So no item is lost to its judge, nor to its own text. In an outage, events go on being handled and each costs one failed
call.

**`apply` judges nothing.** It takes `index.one_at_a_time()` before it writes any story, finds the item still without a
place, asks `index.nearest` again with the same vector, and answers `Stale` only when the offered stories are not the
same ones, or when the answer would not be taken as it was: a title that has joined meanwhile can tell the item apart
from the story it was to join. A story placed elsewhere in the index disturbs nobody. `StoryRepository.save` writes only
over the version it was read at; a story that moved is `Stale` too. An event's last round resumes nobody's waiting work:
events handled at once resume the same item, and none is to fail because another was faster.

**A story means what its lead says.** Its vector comes from the text its words come from. An item that joins adds its
titles' versions and leaves the vector, so a story does not drift with every join. Only the lead's text gives a story
without a vector one.

**Another story of a held address was first seen when the address last was**, not when the address first was: the feed
goes by that time, and news would be filed under an old date.

**An item that says nothing** (no title, no text) asks no model: it founds a story headed `Untitled story`, without a
vector, or stays in the story that holds it.

**A story is published when its members, headline, summary or lead changed**, and then only. A sighting moves
`last_seen` in Story desk's own records and says nothing. "Members" is which items, not their revisions.

**One headline function**, `headline_of`, and it always has an answer. First that passes `check_line`:

1. the model's line; 2. the same with what was refused made harmless; 3. the item's title (`ReadyItem.title`: the one
   that tells it apart, or else the one that changed last, the page's before a source's); 4. the same made harmless; 5.
   `Untitled story`.

Every candidate is first pruned of what cannot be seen (`check_line` takes every emoji that stays whole, the flag of
Wales too) and has its HTML entities decoded once. Made harmless: a URL is dropped, a host name loses its dots
(`Example.com` becomes `Example com`), a mention its `@`, markup its signs, and a line over the limit is cut at a word
and ends with an ellipsis. The limits are 18 words and 300 characters (`MAX_CHARACTERS`), for every checked line. Of the
marks piled on one letter five stay, more than any script needs; a pile is drawn over the lines around it. So
`LineRefused` is gone: no headline parks an item. The prompt asks for the same: at most 18
words, a product without its domain.

**The summary** comes in the same model call and the same answer. Each line passes pruning and `check_line` or is left
out; at most `MAX_SUMMARY_LINES` stay. An item whose page could not be read has none, whatever the model wrote.

**Vectors of two models cannot be compared.** The start stops when the index holds vectors of another model than
`embed_model`, and names both. An endpoint can also come to serve another model under the same name. When the length of
its vectors differs, those held of another length are not compared and each placing logs a warning. Nothing stops: the
older stories are then not offered, as after emptying the table.

## Frozen signatures

```python
# checked_line.pruning                                                              # added
def pruned(raw: UntrustedText) -> UntrustedText
    # without what a reader cannot see (default-ignorable, format and private-use characters), emoji sequences whole,
    # and with at most five marks on a letter
def readable(raw: UntrustedText) -> str             # storable, pruned and trimmed: what a model is sent, "" when nothing
# checked_line.line
MAX_CHARACTERS: Final = 300                                                         # added

# models.port
type ModelError = Literal["unavailable", "unanswered", "malformed", "refused"]       # `unanswered` added
PromptRef.text: str                                                                 # added: what the prompt file says
type JudgeDatum = UntrustedText | CheckedLine | tuple[CheckedLine, ...] | datetime | tuple[StoryId, ...]   # wider
@final @dataclass(frozen=True, slots=True) class JudgeTask[A: BaseModel]:
    prompt: PromptRef; data: Mapping[str, JudgeDatum]; answer: type[A]
    about: Mapping[str, str]                                                        # added: ids, for the trace only
    # construction refuses an `answer` model with a field typed `str`, in a nested model or a container too
# models.openai_compatible
@final @dataclass(frozen=True, slots=True) class LangfuseTracing:                   # added
    host: str; public_key: str; secret_key: SecretStr
class OpenAICompatibleModels:                       # satisfies ModelPort; never sends `tools`; re-validates every answer
    def __init__(self, *, base_url: str, api_key: SecretStr, judge_model: str, embed_model: str,
                 timeout_seconds: float, tracing: LangfuseTracing | None) -> None   # `tracing` in place of `tracer`
    async def aclose(self) -> None                                                  # added; sends what is not yet sent
# deleted: observability.port, observability.off, observability.langfuse

# persistence.ports.WaitingWork, added (`park`, `due` and `done` stay as they are)
async def oldest(self, trigger: Trigger) -> Parked | None       # tried longest ago; reads only, counts nothing
async def failed(self, subject: str, reason: str, trigger: Trigger) -> ParkResult   # `park`, and one attempt counted

# story_desk.domain.headline
class HeadlineAnswer(BaseModel): headline: UntrustedText; summary: tuple[UntrustedText, ...]   # `summary` added
@final @dataclass(frozen=True, slots=True) class StoryWords:                        # added
    headline: CheckedLine; summary: tuple[CheckedLine, ...]
def headline_of(written: UntrustedText | None, title: UntrustedText) -> CheckedLine              # added
def words_of(answer: HeadlineAnswer | None, title: UntrustedText, *, readable: bool) -> StoryWords   # added
# story_desk.domain.placement
type PlacementError = ModelFailed | NotOffered                                      # LineRefused deleted
class Near: story_id, versions, held_at: int | None = None; told_apart(arrived), titles_telling(arrived)   # moved here
    # `held_at`: the revision of the item in hand that the story holds, if it does
def first_step(near: Sequence[Near]) -> NewStory | AskJudge     # `nearest` applies the distance and the number
def is_attempt(error: PlacementError, *, others_answered: bool) -> bool             # added
def accept(answer: SameStoryAnswer, offered: Sequence[Near], arrived: ItemEvidence)
    -> Result[Same | Development | New, NotOffered]             # `Same` as a story told apart becomes `Development`
# story_desk.domain.versions: versions_named, titles_of (committed, done)
def told_apart(story, arrived: ItemEvidence, *, held_at: int | None = None) -> bool              # `held_at` added
def titles_telling(story, arrived, *, held_at=None) -> tuple[UntrustedText, ...]    # added: the titles that tell it apart
# story_desk.domain.titles: titles_since, newest_title (committed, done)
# story_desk.domain.story
Story.summary: tuple[CheckedLine, ...]                                              # added, and to `found`, `as_event`
Story.versions: tuple[frozenset[Version], ...]                                      # added; not in `StoryChanged`
def found(item, lead, headline, summary, versions, seen, follows, *, held: bool, now) -> Story   # both added
def joined(story: Story, item: Member, versions, seen: datetime, *, now: datetime) -> Story
def reread(story: Story, item: Member, versions, words: StoryWords | None, *, now: datetime) -> Story      # added
    # the item's newer text; `words` when it is the lead's first one
def worth_telling(before: Story | None, after: Story) -> bool                       # added
# story_desk.ports: MeaningIndex (one_at_a_time, embedding_models: committed)
async def nearest(self, vector, *, k: int, max_distance: float) -> tuple[StoryId, ...]           # was: tuple[Near, ...]
async def get(self, story_id: StoryId) -> Vector | None                                          # was: Near | None
async def put(self, story_id: StoryId, vector: Vector) -> None                                   # without `versions`
class ModelAnswers(Protocol): async def note(self) -> None; async def since_tried(self, item_id: ItemId) -> bool   # added
HeldItemRepository.ready(self, item_id, *, arriving=None) -> ReadyItem | None   # same signature, new meaning: above
    # `None` while a half is missing, or once a story holds the item at the newest evidence's revision or a later one
ReadyItem.excerpts: tuple[UntrustedText | None, ...]            # added: one for each source title
ReadyItem.told_by: UntrustedText | None = None                  # added: the title that tells it apart, once known
ReadyItem.title, .excerpt                                       # properties: the one it goes by, and what came with it
def apart_from(self, near: Near) -> ReadyItem                   # added
StoryRepository.save(self, story: Story, *, over: int | None) -> Literal["saved", "moved"]       # was: -> None
StoryDeskScope.index: MeaningIndex; StoryDeskScope.answers: ModelAnswers (properties)   # added
@final @dataclass(frozen=True, slots=True) class Placement:                         # replaces the one of S1
    item_id: ItemId
    title: UntrustedText                                        # the one its news goes by
    outcome: Same | Development | New | PlacementError
    vector: Vector | None; offered: tuple[StoryId, ...]; words: StoryWords | None
class Placer(Protocol):
    async def place(self, item: ReadyItem, held_story: StoryId | None) -> Placement
    async def offered(self, scope, item, vector, held_story) -> tuple[Offered, ...]              # asks no model
        # one home for "which stories are near enough": `place` and `apply` both ask it
@final @dataclass(frozen=True, slots=True) class Offered: near: Near; story: Story
# story_desk.app.judges.Judges(*, models, same_story_prompt, headline_prompt): meaning, verdict, words
#   the questions to the models without a database, which `evaluate-placement` asks too
# story_desk.app.placers.JudgedPlacer(*, models: ModelPort, units: UnitOfWork[StoryDeskScope], nearest_k: int,
#   max_distance: float, same_story_prompt: PromptRef, headline_prompt: PromptRef); LinkPlacer deleted
# story_desk.adapters.repositories: PgVectorIndex(session, *, model); SqlStoryDeskScope(..., embed_model: str)

# story_desk.main.JudgementSettings, which StoryDeskSettings extends and `evaluate-placement` reads alone
model_base_url: AnyHttpUrl; model_api_key: SecretStr; judge_model: str; embed_model: str
model_timeout_seconds: PositiveFloat = 30.0
nearest_k: PositiveInt = 5; max_distance: PositiveFloat = 0.35                      # set from the pair set's numbers
tracing: Literal["off", "langfuse"] = "off"; langfuse_host: AnyHttpUrl | None; langfuse_public_key: str | None
langfuse_secret_key: SecretStr | None                                  # the three required together with "langfuse"

# consumer_api.domain.view.ViewStory, added
follows: StoryId | None; summary: tuple[CheckedLine, ...]; folded_in: tuple[CheckedLink, ...]; changed_at: datetime
earlier: CheckedLine | None                     # the followed story's headline, joined in when the feed is read
# consumer_api.ports.ViewRepository
async def apply_story(self, story: StoryChanged, *, changed_at: datetime) -> UpsertResult        # the event's time

# launcher: `<cli> evaluate-placement [--pairs FILE]`
```

Prompts are `services/story_desk/src/story_desk/prompts/<name>.v<version>.md`. A `PromptRef` is one that has been read:
Story desk's `main` reads them and the model port is handed what they say, so a missing file stops the start. Story
desk's new revision adds `story_vectors`, `model_answers`, `stories.summary` and `stories.versions`; the Consumer API's
adds the four columns (`changed_at` starts as `first_seen`). The membership key does not change. `stories.versions`
holds a list for each title, never one merged list; a story told before this slice gets the versions of its headline,
which was its title. `nearest` compares every held vector: an index of pgvector's needs one fixed length, and can miss
one.

pgvector lets only a superuser create its extension, and the service's login is none. So `compose.yaml` creates it in a
step of its own before `migrate story-desk`, also in a volume made before this slice, and the revision's `CREATE
EXTENSION IF NOT EXISTS` then has nothing to do. An operator with a database elsewhere creates it once.

`compose.yaml` runs `examples/model-stub` in place of a model until `MODEL_BASE_URL` is set. It compares the words of
titles and judges no news.

## The feed

`updated` is `changed_at`, for the entry and for the feed. `published` and the order stay `first_seen`. An entry's
`<summary type="html">` holds, each part only when there is one: the summary lines; `Update to: <earlier headline>`; the
links folded into the story, without the lead's. Every value is escaped. `_FORMAT` goes up by one. The earlier headline
is part of the page's validator: it can change while the entry's own version stays.

## Measuring the judgement

`services/story_desk/evaluation/pairs.yaml` holds labelled pairs: `id`, two items (`title`, `text` in our own words,
`link`), and `same`, `development` or `new`. At least 40 pairs, a third of them hard: two versions of one program, the
same release told by two sites, one company twice in a day, a rumour and its confirmation, an outage and its report.

`evaluate-placement` runs them through the code the service runs, with the configured model, and prints each **wrong
join** (`new` or `development` judged `same`: news lost) and each **wrong split** (`same` judged otherwise: news
repeated) by pair id, the two totals, and each pair's distance and rank among all stories. Every second item is placed
among the stories of all the first ones, so `nearest_k` and `max_distance` are measured too, and `same` as another
pair's story is a wrong join. A development judged `new` is in the list and in neither total.

It needs the model settings and no database. The slice's pull request states the numbers with the model's name, and
`max_distance` and `nearest_k` come from them. A wrong join costs more than a wrong split, so a tie between two settings
goes to the fewer joins. CI does not run it: it costs money and its answer moves.

## Green when

1. Conformance: `ModelPort` against a stub server (`unavailable` on 503, `unanswered` on 400 and timeout, `malformed`,
   `refused`; no `tools` and no hidden character in any request; with tracing on, the trace holds the prompt's name and
   version, the ids and the texts, also of a call that ran out of time).
   `WaitingWork.oldest` and `failed` on the fake and on Postgres. `MeaningIndex` and `StoryRepository.save` on Postgres
   only, because their rules live in SQL: write no fake that repeats them.
2. On Postgres, through the intake: two items joining one story at once are both its members; 30 items arriving in an
   outage of the model are all placed after it, none lost; another text of a placed item that arrives in the outage is
   judged after it; 25 different items at once are judged once each; an
   item that alone gets no answer is told by its title while others are placed, and not asked about again; two
   waiting items resumed at once by two events are each placed once.
3. Identity: a title-only story whose text arrives keeps its id and gains its summary. Another text judged a development
   founds a second story that follows the first. `Tool 1.2.304` and `Tool 1.2.305` are never one story, whatever the
   model answers (the stub answers `same`): as two items; as one address whose title alone changed; as a title-only
   story whose first text is the next version's; and as a third item, after `Tool 1.2.304 and 1.2.305` has joined the
   story of `1.2.304`. One address whose source renames it to `1.2.305`, whose page then has a typo corrected and then
   takes the new title too, gives exactly one story of `1.2.305` when the judge answers `same` from then on; so does an
   item whose two titles name different versions from the start, however often its text is edited. When one source
   renames an item to `1.2.305` and another edits its own title, in one revision or in two of which only the second is
   handled, `1.2.305` is told. Two such sequences: (a) two sources both say `Tool 1.2.304`; revision 2, the first says
   `Tool 1.2.305`, is skipped; revision 3, the other says `Tool 1.2.304, a thing`. (b) One source and its page; revision
   2, the source says `Tool 1.2.305`, is skipped; revision 3, the page's title becomes `Tool 1.2.304 | Docs`. The second
   story goes by the title that names `1.2.305`: it is the first one the judges get, and its headline when none answers.
   And all this holds when the first story has no vector: the index was emptied, or its embedding was refused. An
   address that changes to `1.2.305` when another source has told it joins that story and founds none. A title-only
   item's excerpt is in what is embedded and in the judge's data, and after a renaming it is the new one. A first text
   that comes with an edited title gives its story the summary when the judge says `same`. `Firefox 145` renamed
   `Firefox 146` at one address is asked of the judge, also when the page's first text comes with the new title.
4. `headline_of` gives a line that passes `check_line` for every title (Hypothesis, and a list of real ones: host names,
   entities, markup, nothing at all, only invisible characters).
5. Protocol test (d), end to end with the model stub, its events sent straight to `items`: the same event twice at once,
   one commit; two near-duplicates from two sources at once, one story whose feed entry lists the second link; a
   development's entry reads `Update to:`.
6. Signals on `/metrics`: model calls by outcome; items seen over an hour ago that have no story; when the newest story
   was founded. The last two are read from the database at each scrape.
7. `evaluate-placement` run with a real model, its numbers in the pull request.
8. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

Mutation probes: take the lock after the first write (2 goes red); count `unavailable` as an attempt (2); count
`unanswered` always, or never (2); compare the whole index's newest change in place of the offered stories (2); skip
`told_apart` (3); go by the newest title (3); merge a story's versions into one set (3); leave `ready` as it is (2);
found an address's second story with `held=False` in `_place` (3: it takes the first one's id). S1 already passes
`held`, and no test of its own can reach that branch, since `ready` gives no item that has a story.

## What it costs

- A desk cannot be rebuilt from `items` alone. A repeated judgement can come out differently, and even a perfect judge
  would not help: which of two items founds the story they share, and so its id, depends on which is handled first, and
  Kafka orders nothing across partitions. What was told is read back from `stories` instead (S4).
- Every title edit at a known address is one more judge call, a corrected typo too.
- Versions of two parts or one (`Python 3.14`, `Firefox 146`), and those run into other letters (`go1.24.1`), are told
  apart by the model, and it can be wrong.
- Exact comparison takes two spellings of one version for two (`v5.1` and `5.1.0`, `1.2.0-rc1` and `1.2.0rc1`), and a
  date or a network address with dots for a version. The news is then told twice, the second time as a development. None
  is lost.
- An item whose titles name two versions from the start (the page still says `1.2.304`, its source `1.2.305`) is told
  apart from another source's story of `1.2.305` too, and founds one that follows it.
- A story made from titles that name two versions, as of any item renamed over an unchanged page, holds both. Whether
  another item of the older one joins it is left to the judge.
- A source that shows a known address for the first time is asked nothing about its title, also when it names a new
  version: it is a sighting. The title reaches the judge with the next revision (S3 says when that is).
- Placing is one transaction at a time. Each is a query over every held story and a few writes; the model calls run side
  by side.
- An item costs up to three model calls in a row (its meaning, the judgement, the words), and again when what it was
  judged by has changed. At 30 s each they can take longer than the 60 s the hop waits. The hop then sends the event
  again; what was committed meanwhile is answered from the stored reply, and the calls of the rest are spent twice.
- After an outage, events handled at once try the same waiting item. One places it, the calls of the others are wasted.
- An item that gets no answer keeps its place in the line until others have been placed `waiting_max_attempts` times.
  Till then each event that has nothing of its own to place asks about it again, up to 30 s each.
- With an endpoint that answers some and not others, an item can run out of attempts by bad luck. It is told by its
  title, and what it says can be told twice.
- An item placed after its last attempt without an embedding has no vector, so nothing joins its story, unless its lead
  is judged again later.
- Two models whose vectors have one length cannot be told from each other under one name.
- Story desk does not start while its database is down: it could not tell whether the vectors are of its model.
- Pruning takes the marks that steer how letters join or run in some scripts (the zero-width non-joiner of Persian, the
  right-to-left mark). The letters stay.
- With tracing on, the sources' texts are stored in the operator's Langfuse.
- Stories placed before this slice have no vector, so nothing joins them.
- Changing the embedding model has no command yet: the start check says so, and the operator empties `story_vectors`,
  after which older stories are no longer offered.

## Steps

| Step | Packages | After |
|---|---|---|
| S2.1 Model port, pruning, waiting work | `models`, `observability`, `checked_line`, `persistence`, dependencies | S1 |
| S2.2 Placement and its words | `story_desk`, `launcher`, `compose.yaml`, the pair set | S2.1 |
| S2.3 The feed | `consumer_api`, protocol test (d) | S1 (the contract holds the fields); (d) after S2.2 |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: place items into stories by meaning' -- <owned paths>`
