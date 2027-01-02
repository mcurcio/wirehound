# S2 · Meaning: Story desk places items with the sameness judge

**Delivers:** one story per piece of news, however many sources carry it. A language model, the **sameness judge**,
decides for each item whether it tells the news of a story Story desk already holds, or news of its own (which may
follow an earlier story). Every decision is written down whole, with what it was made from. Each story gets a headline
and, when its page could be read, a summary of one to three lines, and the feed shows them. One command measures how
often the desk gets it wrong. `LinkPlacer` is deleted: there is no link-only mode.

**After:** S1. **Beside:** S3, R1, D1 (disjoint files).

The first cut of this slice (PR 2's first commits) placed items by meaning with rules of its own: plain code that told
two versions apart, an address that followed itself, a page's first text that improved a story without a judge. The
sameness design replaced those rules with one judge and one record of what it decided; this page describes what was
built on that design.

## Words

| Word | Is |
|---|---|
| reading | what the judge reads of a report (`ReportReading`: its titles, its text or a source's excerpt, when it was seen) or of a story (`StoryReading`) |
| description | what a story is about, in the judge's words: its subjects, what happened (`happening`), which one of its kind it is (`occurrence`: a version, a date), and when |
| subject | what news is about (a product, a project, a person), with its aliases: the other names it goes by |
| guide | the plain-text rules the judge goes by ("what counts as the same news") |
| graded pair | two readings a person has graded `same-news` or `different-news`; the judge is shown the nearest few as examples |
| judge version | a guide and its set of graded pairs, under one fingerprint |
| bundle | a judge version as files: `guide.md`, `examples.json`, `bundle.json` |
| fingerprint | `sha256:<64 hex>` of some content; a judge version's is of its guide and its example set |
| version in force | the judge version Story desk places under; the install names it, Story desk records it at start |
| candidate finder | what finds the stories an item may belong to: by meaning (nearest vectors) and by the subjects it names |
| placement record | one decision, appended once and never changed: what was placed where, by which judge, prompt, model and version, from which candidates and examples |
| seed case | two invented items and what they are to each other: `same`, `follows` or `new` |
| store eval | the seed cases placed through the whole desk on an empty scratch database, with the configured models |
| lost revision | an item revision no judge answered for within its attempts: no story is founded for it |

## Scope

| Unit | Holds | Where |
|---|---|---|
| U1 sameness | readings and fingerprints; judge versions and the bundle format; the shipped default bundle; the example picker and its reading-vectors port; the judge's three questions (`place`, `describe`, `compare`); seed cases | `packages/sameness`, `primitives.fingerprint` |
| U2 Story desk | stories as events, with subjects and aliases; the placement log; the version archive and the version in force; the loader; the candidate finder on Postgres tables; the reading-vectors adapter; what happens when the judge cannot answer | `services/story_desk` |
| U3 store eval | the `store-eval` command, its report, and the seed cases shipped in the repository, run through the same placing core | `story_desk.app.store_eval`, `store_report`, `src/launcher` |

Placing and measuring share one definition: the tick's handler and the store eval both run `app.placing.Placing`.

**Kept from PR 2's first cut:** the model port and its OpenAI-compatible adapter (`unanswered`, `PromptRef.text`,
`JudgeTask.about`, no `str` field in an answer), pruning of what a reader cannot see (`checked_line.pruning`), waiting
work's `oldest` and `failed`, `headline_of` and `words_of` with the summary, and the feed's summary, `Update to:` and
folded-in links (`consumer_api`).

## How an item is placed

**One placing core.** `Placing.decide(item, held_story)` makes every model call, with no transaction open:

1. the report's vector (`CachedReadingVectors`; a failed embedding is a judge failure);
2. the finder's candidates, in a short read transaction: the stories nearest by meaning (at most
   `STORY_DESK_CANDIDATE_LIMIT`, none farther than `STORY_DESK_MAX_DISTANCE`), then as many more that share a subject
   whose name or alias the report contains, and those subjects. The story that holds the item already is always
   offered;
3. the examples: the graded pairs of the version in force nearest the report (`sameness.examples.pick_examples`, at
   most `STORY_DESK_EXAMPLE_LIMIT`);
4. `judge.place`, asked even with no candidates; not asked when the one story offered lies within
   `STORY_DESK_JOIN_DISTANCE` (not set by default);
5. the words (headline and summary) of a story the verdict founds, or of a story whose lead can now be read for the
   first time.

A tick decides and commits one item (`app.handlers.TickHandler`): the newest never tried, else the one that has waited
longest (on most minutes only of the news, when `STORY_DESK_OLD_EVERY_MINUTES` is set: `domain.pace`); an item event only stores. The verdict of step 4 is kept (`kept_verdicts`) before step 5, and used again
while the judge would be asked the same question. The calls share `STORY_DESK_PLACING_TIMEOUT_SECONDS`; the one it runs
out on is `unanswered`. The item is taken in hand (`item_in_hand`) before any of it: a try that ends without saying how
is known by the next tick, which puts the item behind the others (`failures.unfinished`).

`Placing.commit(scope, decision)` makes no model call, in one transaction:

1. `placements.one_at_a_time()`, an advisory lock, before any story is written;
2. `Stale` when the item is no longer ready at the decided revision, another story now holds it, or
   `finder.still_holds` is false: the finder's query run again would offer other stories or subjects. Only a change in
   what it would offer sends the item back, so two near-duplicates decided at once end in one story, and a placement
   elsewhere disturbs nobody;
3. the subjects the judge named are applied (a new subject, or a new alias of a known one);
4. the story is founded, joined or reread, and saved over the version it was read at (`moved` is `Stale` too);
5. the placement record is appended, the finder's vector of a story's lead kept current, the waiting work done, and
   `answers.note()` records that the models placed an item, when the judge was asked.

**No story without the judge.** Every story's description is the judge's. Which story an item belongs to, and which
story it follows, is the judge's alone: no address or title founds or follows one. A held item's newer revision is
judged with its holding story offered; `same` moves the member to that revision, `new` founds a second story of that
address (its id from `identity.story_id_of(item, revision, held=True)`).

**The judge version in force** is read once at start: the bundle in `STORY_DESK_JUDGE_BUNDLE`, which has to have the
fingerprint `STORY_DESK_JUDGE_VERSION` names (else the start stops, naming the fingerprint it computed), or with
neither set the shipped default bundle. `app.versions.take_up` archives it and records it in force. Every placement
record names it.

**When the judge cannot answer** (S2.4). The waiting-work subject is the item revision (`<item_id>/<revision>`), so a
newer revision starts its attempts anew.

| Failure | Attempt? | Then |
|---|---|---|
| `unavailable` | never | parked; an outage loses nothing, however long. As good as never tried once the models have placed another item |
| `unanswered` | only when the models have placed another item since this one was last tried | `failed`, else parked |
| `malformed`, `refused`, `NotOffered` | always | `failed` |

Past the bound (`STORY_DESK_WAITING_MAX_ATTEMPTS`) a judge failure loses the revision: no story is founded, it is
logged by id, revision and reason (never its text), and `ready()` no longer answers it. A failure of the words after a
verdict is carried out on the verdict with the title as the headline. Reasons are a closed vocabulary
(`judge-model-unanswered`, `words-not-offered`, ...).

**Vectors.** A reading's vector depends on the embedding model, not on the judge version: `reading_vectors` caches it
by model and reading fingerprint, and the cache never wins (emptied, every answer is the model's). The finder keeps
each story's lead vector in `story_vectors`. The start stops when those vectors are of another model than
`STORY_DESK_EMBED_MODEL`.

**Tracing** is one decision per install: `TRACER=langfuse` sends every model call whole (instructions, data, reply,
the prompt's name and version, and the ids in `about`, the placement id among them) to the install's Langfuse project;
`TRACER=off` sends nothing. The variables carry no service prefix.

## Steps, their files and their frozen surfaces

The interfaces were frozen in code at `3f07130` (bodies raised `NotImplementedError`); every docstring there is part
of the contract. Each step then filled in its own files.

### S2.1 Tracer: one item through Story desk on the sameness judge, and the store eval on a seed case

Owns: `primitives.fingerprint`; `packages/sameness` (all but `describe.py`, `compare.py` and their tests, and the
`placement.yaml` and `aliases.yaml` seed files); `observability.tracing`; `packages/models/**`;
`services/story_desk/**` (all but `domain/attempts.py`, `app/failures.py`, `app/store_report.py`,
`adapters/metrics.py` and their tests); `examples/model-stub/**`, `compose.yaml`, `tests/e2e/**`, `tests/typing/**`,
`tests/test_interfaces.py`.

```python
# primitives.fingerprint
Fingerprint = NewType("Fingerprint", str)                       # "sha256:<64 hex>"; FINGERPRINT_PATTERN
def fingerprint_of(content: bytes) -> Fingerprint
def fingerprint_of_parts(*parts: str) -> Fingerprint            # length-prefixed: ("ab", "c") != ("a", "bc")

# sameness.readings (pydantic, frozen, extra="forbid")
class ReportReading: kind="report"; titles: tuple[UntrustedText, ...]; text: UntrustedText | None; readable: bool
    seen: AwareDatetime                                         # titles and text pruned to JUDGED_CHARACTERS = 12_000
class KnownSubject: kind="known"; subject_id: SubjectId; alias: SubjectName | None
class NewSubject: kind="new"; name: SubjectName                 # SubjectChoice: discriminated on `kind`
class StoryDescription: subjects; happening; occurrence; happened_at; written_under: Fingerprint   # .fingerprint
class SubjectReading: subject_id; name; aliases
class StoryReading: kind="story"; story_id; subjects: tuple[SubjectName, ...]; happening; occurrence; happened_at
    lead: ReportReading                                         # Reading = ReportReading | StoryReading
class GradedPair: pair_id: PairId; a: StoryReading; b: StoryReading | ReportReading
    grade: Literal["same-news", "different-news"]; graded_by; graded_at; source: str | None
def meaning_text(reading: Reading) -> UntrustedText             # what is embedded, EMBEDDED_CHARACTERS = 4_000
def reading_fingerprint(reading: Reading) -> Fingerprint

# sameness.version (frozen dataclasses; each fingerprint derived at construction)
class Guide: text                                               # fingerprint of the text
class ExampleSet: pairs                                         # sorted by pair_id; a duplicate id raises ValueError;
                                                                # no pairs fingerprints as "none"
class JudgeVersion: guide; examples; parent: VersionFingerprint | None = None; evidence: Evidence | None = None
    # fingerprint = fingerprint_of_parts("guide", guide.fp, "examples", examples.fp): neither parent nor evidence
    # ValueError when evidence.computed_for != fingerprint;  .ref -> JudgeVersionRef(version, guide, examples)
class Evidence: computed_for; runs: tuple[Url, ...]; dataset: str | None; counts: dict[str, NonNegativeInt]

# sameness.bundle                                               BUNDLE_FORMAT = 1; the fingerprint is never stored
def parse_bundle(files: Mapping[str, bytes]) -> Result[JudgeVersion, BundleRefusal]
def read_bundle(files, *, named: VersionFingerprint) -> Result[JudgeVersion, BundleRefusal]   # "not-named" + computed
def write_bundle(version: JudgeVersion) -> dict[str, bytes]     # canonical JSON; parse_bundle(write_bundle(v)) == Ok(v)
class BundleRefusal: kind; detail; computed   # missing-file, not-utf8, not-json, unknown-format, invalid,
                                              # evidence-for-another-version, not-named

# sameness.tasks
class PlaceTask: report; candidates: tuple[StoryReading, ...]; subjects: tuple[SubjectReading, ...]; version
    examples: tuple[GradedPair, ...]; about: Mapping[str, str]
class Same: story_id; subjects                  class New: description; follows: StoryId | None   # Verdict
class ModelFailed: error: ModelError            class NotOffered: id                              # JudgeError

# sameness.examples
class ReadingVectors(Protocol):
    async def vectors(self, readings: Sequence[Reading]) -> Result[tuple[Vector | None, ...], ModelError]
async def pick_examples(examples: ExampleSet, case: Sequence[Reading], vectors: ReadingVectors, *, limit: int)
    -> Result[tuple[GradedPair, ...], ModelError]
    # nearest first (minimum cosine distance; a missing vector counts as 1), ties by pair_id; never the case itself;
    # no vector asked with no examples or limit 0

# sameness.rendering: instructions(prompt, guide) -> PromptRef (the mechanics prompt, then the guide);
#   report_datum, story_datum, subject_datum, example_datum -> JudgeDatum (examples carry no ids)
# sameness.place
async def ask_place(models: ModelPort, prompt: PromptRef, task: PlaceTask) -> Result[Verdict, JudgeError]
    # NotOffered names the first id not offered; New.description.written_under = the guide's fingerprint
# sameness.judge
class Mechanics: place; describe; compare: PromptRef            class JudgeSetup: prompt: Fingerprint; model: str
class SamenessJudge: __init__(*, models, mechanics, judge_model); setup; place; describe; compare
# sameness.seeds
class SeedItem: title; text; link: CheckedLink
class SeedCase: id; first; second; label: Literal["same", "follows", "new"]; aliases: bool = False
# sameness.files (the only module that does I/O; all raise primitives.errors.UnusableFile)
DEFAULT_VERSION                                                 # a test holds it equal to the default bundle's
def mechanics() -> Mechanics                                    # each version is its prompt text's fingerprint
def default_bundle() -> dict[str, bytes]; def read_bundle_dir(path) -> dict[str, bytes]
def seed_cases() -> tuple[SeedCase, ...]

# models.port
type JudgeDatum = UntrustedText | CheckedLine | datetime | UUID | bool | tuple[JudgeDatum, ...]
    | Mapping[str, JudgeDatum] | None                           # nested data rendered as JSON
OpenAICompatibleModels(..., tracing: LangfuseProject | None)
# observability.tracing
class LangfuseProject: host; public_key; secret_key
class TracingSettings: tracer: Literal["off", "langfuse"]; langfuse_host; langfuse_public_key; langfuse_secret_key
    def project(self) -> LangfuseProject | None                 # no prefix; a missing variable is named
def trace_openai(project: LangfuseProject) -> Callable[[], None]

# story_desk.domain
#   placement: PlacementId (UUIDv7, minted before the judge is asked), IndexMark, ItemRevisionRef(item_id, revision)
#     with .subject and of_subject; Joined; Founded; FinderRef(version, mark); OfferedRef(stories, subjects,
#     descriptions); PlacementRecord(placement_id, report, outcome, cause="arrived", judge: JudgeSetup,
#     version: JudgeVersionRef, examples_read, finder, offered, subjects)
#   story: Story(story_id, version, follows, description, subjects, lead_reading, headline, summary, lead,
#     lead_item_id, members, first_seen, last_seen); found(item, lead, reading, description, subjects, words, seen,
#     follows, *, held, now); joined(story, item, subjects, seen, *, now); reread(story, item, subjects, reading,
#     words | None, *, now); reading_of(story, names) -> StoryReading; next_version, sighted, worth_telling, as_event
#   identity: story_id_of(item_id, revision, *, held) only
# story_desk.ports
#   ReadyItem.reading() -> ReportReading, .revision; HeldItemRepository.ready(...): None once the newest revision is lost
#   StoryRepository: story_of_item, get, readings(ids) -> tuple[StoryReading, ...],
#     save(story, *, over: int | None) -> "saved" | "moved"
#   SubjectRepository: readings(ids); apply(choices, *, under: Fingerprint, new_id) -> tuple[SubjectId, ...]
#   PlacementLog: one_at_a_time(); append(record) -> "added" | "held"; is_empty()
#   JudgeVersions: archive(version) -> "added" | "held"; put_in_force(fingerprint)
#   Candidates(stories, subjects, mark, finder)
#   CandidateFinder: fingerprint; candidates(report, vector | None); still_holds(report, vector, answer) -> bool;
#     recorded(story_id, lead_vector); embedding_models()
#   ModelAnswers: note(); since_tried(subject: str)
#   StoryDeskScope: held, verdicts, in_hand, stories, subjects, placements, versions, finder, waiting, answers
# story_desk.app
#   placing: Judged(verdict, words | None) | JudgeFailed(error) | WordsFailed(verdict, error);
#     Decision(placement_id, item, held_story, report, vector, candidates, offered, subjects, examples, version,
#     outcome); Placing(*, judge, words, vectors, version, units, clock, example_limit, seconds).decide / .commit
#   words: WordsJudge(*, models, prompt).words(report, *, earlier) -> Result[StoryWords, ModelFailed]
#   versions: take_up(units, version)
#   handlers: ItemSeenHandler(clock), ItemEvidenceHandler();
#     TickHandler(placing, units, emitter, clock, *, oldest_tick, pace); Plan = Decision | Parked | None
#   store_eval: CountedModels(models).calls; Measured(case, answer, found_first, model_calls, seconds) with
#     wrong_join, wrong_split; StoreNotEmpty; measure(cases, *, placing, units, counted, clock)
# story_desk.adapters
#   tables (the migration's columns): stories gains description, lead_reading, summary (jsonb), loses versions;
#     subjects, subject_aliases, story_subjects, judge_versions, versions_in_force, placements, story_vectors,
#     reading_vectors, model_answers, kept_verdicts, item_in_hand; every table with the four audit columns
#   repositories: SqlStories, SqlSubjects, SqlPlacementLog, SqlJudgeVersions,
#     SqlStoryDeskScope(session, *, waiting_max_attempts, finder: FinderSettings)
#   finder: FinderSettings(embed_model, limit, max_distance); TablesFinder(session, settings)
#   vectors: CachedReadingVectors(*, models, units, embed_model)
#   migrations/versions/0002_sameness: empties members and stories, then creates the tables above
# story_desk.main
#   JudgementSettings (model_*, candidate_limit=5, max_distance=0.35, example_limit=4, judge_bundle and
#     judge_version, both or neither): models(tracing), finder(), version()
#   StoryDeskSettings(JudgementSettings): database_url, hop_token, waiting_max_attempts=5
#   StoreEvalSettings(JudgementSettings): store_eval_database_url (alias STORE_EVAL_DATABASE_URL)
#   check_embedding_model; create_app; store_eval(settings) -> str; bundle_fingerprint(directory) -> str
```

Errors: a refused bundle or a missing prompt is `UnusableFile` at start; vectors of another embedding model are
`OtherEmbeddingModel`; a scratch store that holds placements is `StoreNotEmpty`; a model that is `unavailable` or
`unanswered` during the store eval is `Unavailable`.

The prompts are `packages/sameness/src/sameness/prompts/{place,describe,compare}.md` (the mechanics: how to answer)
and the default bundle's `guide.md` (the rules). The headline judge's prompt stays Story desk's own
(`services/story_desk/src/story_desk/prompts/headline.v1.md`): a description is for the judge, words are for the
reader.

### S2.2 `describe` and `compare`: the judge's other two questions

Owns: `packages/sameness/src/sameness/{describe,compare}.py` and their tests.

```python
# sameness.tasks
class DescribeTask: story: StoryReading; version: JudgeVersion; about: Mapping[str, str]
class CompareTask: a: StoryReading; b: StoryReading | ReportReading; version; examples: tuple[GradedPair, ...]; about
type Comparison = Literal["same-news", "different-news", "unsure"]
# sameness.describe
class DescribeAnswer: subjects: tuple[UntrustedText, ...]; happening; occurrence | None; happened_at | None
async def ask_describe(models: ModelPort, prompt: PromptRef, task: DescribeTask) -> Result[StoryDescription, JudgeError]
    # every subject a NewSubject; written_under = task.version.guide.fingerprint; a ModelError is ModelFailed
# sameness.compare
class CompareAnswer: answer: Literal["same-news", "different-news", "unsure"]
async def ask_compare(models, prompt, task: CompareTask) -> Result[Comparison, JudgeError]   # taken as given
```

Both send the same `story_datum` that `place` sends for a story, with the guide in the instructions and not in the
data. Nothing in M1 calls them yet besides `SamenessJudge`: they are for M4's evaluation and regrouping.

### S2.3 Seed cases, the store-eval report, and the commands

Owns: `packages/sameness/src/sameness/seed_cases/{placement,aliases}.yaml`, `story_desk.app.store_report` and its
test, `src/launcher/__init__.py`, `tests/test_launcher.py`.

```python
# story_desk.app.store_report
def report(measured: Sequence[Measured], *, judge_model: str, embed_model: str, finder: Fingerprint,
           version: VersionFingerprint) -> str
# launcher
<cli> store-eval                    # story_desk.main.store_eval(StoreEvalSettings()), the report printed
<cli> judge-version <directory>     # bundle_fingerprint(directory) alone on a line
```

The seed cases are package data, each file a YAML list of `SeedCase`: `domain.yaml` (9 cases, S2.1's), `placement.yaml`
(PR 2's 45 labelled pairs, relabelled `same`, `follows` or `new`) and `aliases.yaml` (6 cases whose second item names a
subject only by another name). Every case uses invented names and the project's own words; no link is in two cases,
except a second item that reuses its first's link, which is that address's next revision.

`store-eval` migrates the scratch store, refuses one that already holds placements, places every case's first item,
then each second item among all the first items' stories, through `Placing.decide` and `Placing.commit`. The report:
a header (judge and embedding models, finder, version, number of cases); each **wrong join** (news lost: the second
joined a story that does not tell it) and each **wrong split** (news repeated: `same` judged otherwise) by case id; the
two totals; how often the finder offered the first item's story, overall and among the alias cases; model calls and
seconds per item; one line per case. A `follows` judged `new`, or the reverse, is listed and counted in neither total.
Unusable settings are named as `serve` names them, `STORE_EVAL_DATABASE_URL`, `TRACER` and `LANGFUSE_*` without the
`STORY_DESK_` prefix, never with their values; `UnusableFile`, `Unavailable` and `StoreNotEmpty` are each one line,
exit 1.

### S2.4 When the judge cannot answer: attempts, waiting, and giving up

Owns: `story_desk.domain.attempts`, `story_desk.app.failures`, `story_desk.adapters.metrics`,
`services/story_desk/tests/test_failures.py`.

```python
# story_desk.domain.attempts
type Stage = Literal["judge", "words"]
def reason_of(error: JudgeError, stage: Stage) -> str      # <stage>-model-<kind> or <stage>-not-offered, nothing else
def is_attempt(error: JudgeError, *, others_answered: bool) -> bool
# story_desk.app.failures
async def put_back(scope: StoryDeskScope, item: ReadyItem, error: JudgeError, stage: Stage) -> ParkResult
async def drop(scope: StoryDeskScope, parked: Parked) -> None
    # placed already: waiting.done; no longer readable: waiting.failed, so the bound ends it lost
```

`story_desk_items_without_story` still counts lost revisions (an open point below).

## Settings

`STORY_DESK_` before each, except where said. The README's table has them all.

| Setting | Default | Is |
|---|---|---|
| `MODEL_BASE_URL`, `MODEL_API_KEY`, `JUDGE_MODEL`, `EMBED_MODEL` | required | any OpenAI-compatible endpoint, up to and with its `/v1` |
| `MODEL_TIMEOUT_SECONDS` | 30 | for one call |
| `PLACING_TIMEOUT_SECONDS` | 50 | for all the calls of placing one item |
| `OLDEST_TICK_SECONDS` | 300 | a tick older than this places nothing |
| `OLD_AFTER_SECONDS` | 86400 | an item first seen longer ago is old |
| `OLD_EVERY_MINUTES` | 1 | old items have a turn every this many minutes |
| `CANDIDATE_LIMIT` | 5 | stories offered by meaning, and as many more by subject (was `NEAREST_K`) |
| `MAX_DISTANCE` | 0.35 | cosine distance beyond which a story is not offered by meaning |
| `EXAMPLE_LIMIT` | 4 | graded pairs shown to the judge |
| `JUDGE_BUNDLE`, `JUDGE_VERSION` | neither | a bundle's directory and the fingerprint it has to have; both or neither |
| `WAITING_MAX_ATTEMPTS` | 5 | attempts before an item revision is lost |
| `TRACER`, `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` (no prefix) | `off` | `langfuse` needs all three keys |
| `STORE_EVAL_DATABASE_URL` (no prefix) | required by `store-eval` | its scratch store, never a desk's |

## Deleted from PR 2's first cut

- The versions rule (`story_desk.domain.versions`, `told_apart`, `Story.versions`, `stories.versions`): telling two
  versions apart is the judge's, by the guide's "another occurrence is other news".
- Follow-by-address: an address that changed founded a story following its old one. Only the judge says what follows.
- The first-text path (`identity.text_arrival`): a page's first text improved its story with no judge asked. It is now
  a newer revision, judged like any other with its story offered.
- `evaluate-placement`, `app.evaluation`, `adapters.pair_file` and `services/story_desk/evaluation/pairs.yaml`: replaced
  by `store-eval` and the seed cases.
- `app.judges`, `app.placers` (`JudgedPlacer`), `MeaningIndex`, `Near`, the same-story prompt.
- `models.openai_compatible.LangfuseTracing` and `STORY_DESK_TRACING` / `STORY_DESK_LANGFUSE_*`: `observability.tracing`
  and `TRACER` / `LANGFUSE_*`.
- Revision `0002_meaning`, never released: redone as `0002_sameness`, which empties `members` and `stories` (no story of
  S1 has a description), so every held item is placed again on its next event.
- Founding a story by its title when the judge never answers: past its bound the revision is lost instead.

## Deferred to M4

- The `evaluation` package (its ports, Langfuse and off adapters), and any use of Langfuse beyond the optional tracing.
- Oversight: its checks and its training (take in graded pairs, propose a new judge version, datasets, runs, a bundle).
- `GuideInForce` and regrouping stories under a new judge version (a placement's `cause` gains `regroup`).
- Learning's graded pairs and example set: the shipped default bundle holds no examples until then.
- The answer page, and the "not the same news" link on a reader's entry.
- Measuring a Graphiti-based candidate finder against the tables finder with the store eval.

## Green when

1. `fingerprint_of_parts` is length-prefixed; a judge version's fingerprint changes with the guide or any pair, never
   with parent or evidence; `parse_bundle(write_bundle(v)) == Ok(v)`, and each refusal kind has its own input.
2. `pick_examples` answers the nearest first, ties by `pair_id`, never the case itself, and asks no vector for nothing.
3. Tracer, on migrated Postgres with a scripted model: one item founds a story with the judge's description, its
   placement record holds every field, one `StoryChanged` is emitted, and the trace's `about` names the placement.
   Two near-duplicates decided before either commits end in one story. A held item's newer revision is judged with
   its story offered and joins it.
4. A bundle that is not the one named stops the start, naming its fingerprint; with neither variable the default
   loads and equals `DEFAULT_VERSION`; `take_up` archives and puts it in force.
5. `CachedReadingVectors` asks nothing on a hit, answers the model's vectors with the cache emptied, and stores nothing
   on a failed embedding.
6. `describe` and `compare` (S2.2): subjects all new, `written_under` the version's guide, `unsure` kept, a
   `ModelError` is `ModelFailed`.
7. `store-eval` against the model stub and an empty scratch store exits 0 with the header, totals and one line per
   case; a store with placements is refused in one line; `judge-version` on the default bundle prints
   `DEFAULT_VERSION` (S2.3).
8. An outage longer than any bound loses no revision; `unanswered` counts only once others were placed; past the bound
   a judge failure loses the revision, and a newer one is judged afresh (S2.4).
9. The migrations make the mapped tables; the end-to-end protocol tests pass against the model stub.
10. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

Mutation probes: `still_holds` always true (two near-duplicates make two stories); evidence folded into the version's
fingerprint; `read_bundle` without its named check; `commit` without `placements.append`; `unsure` mapped to
`same-news`; `written_under` from the parent's guide; a `follows` answered `same` counted as a split; `unavailable`
counted as an attempt; each of `commit`'s three checks before the finder's (a lost or newer revision, another story
holding the item); `one_at_a_time` without its lock; the offered descriptions read at commit.

## Open points

- **Tracing keeps the full text.** S1's tracer port refused source text in a span by its type; that port is deleted,
  and `TRACER=langfuse` sends prompts and replies whole, the sources' texts included, so that online evaluations can
  grade what the judge saw and said.
- **A record names no trace.** The trace names the placement (`about["placement"]`); a `trace` field on the placement
  record is not built.
- **A lost revision** is given up rather than founding a story by its title. It still counts in
  `story_desk_items_without_story`.
- **One commit at a time.** Placements commit under one lock, and the finder's query is run again inside it, rather
  than any placement since the read making the item stale (which would cost O(n²) judgings for n items arriving
  together).

## What it costs

- A desk cannot be rebuilt from `items` alone: a repeated judgement can come out differently, and which item founds a
  shared story depends on the order of handling. What was told is read back from `stories` instead (S4).
- Every revision of a known address is one more judge call, a corrected typo too.
- An item costs up to three model calls in a row (its vector, the verdict, the words), more when its examples' vectors
  are not cached yet, and again when its commit finds it stale. At 30 s each they can take longer than the hop waits;
  the hop sends the event again, and what was committed meanwhile is answered from the stored reply.
- Placing commits one transaction at a time. Each runs the finder's query again over every held vector.
- With an endpoint that answers some items and not others, a revision can run out of attempts by bad luck and be lost:
  that news is missing until the address changes again.
- Telling two versions apart is now the judge's, and it can be wrong.
- With tracing on, the sources' texts are stored in the operator's Langfuse.
- Stories placed before this slice are deleted by the migration; their items are placed again on their next event.
- Changing the embedding model has no command: the start check says so, and the operator empties `story_vectors` (after
  which older stories are offered by subject only) and may empty `reading_vectors`.

## Land

Each step commits its own paths: `git add -A -- <owned paths> && git commit -m '<message>' -- <owned paths>`.
