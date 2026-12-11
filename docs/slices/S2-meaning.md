# S2 · Meaning: Story desk places items by what they say

**Delivers:** a near-duplicate from a second source joins its story. The model port over any OpenAI-compatible URL,
the Langfuse tracer, the pgvector meaning index, the same-story and headline judges (no tools), and placement
commits one at a time against the index mark. `LinkPlacer` is deleted; there is no link-only mode afterwards.

**After:** S1. **Beside:** S3, R1, D1 (disjoint files). **Packages:** `models`, `observability` (one new module),
`story_desk`.

## Owns

`packages/models/src/models/**`, `packages/models/tests/**`, `packages/observability/src/observability/langfuse.py`,
`packages/observability/tests/test_langfuse.py`, `services/story_desk/**` (S1's files there pass to S2), the
`model-stub` and Story desk entries of `compose.yaml` (of the slices running beside each other, only S2 edits `compose.yaml`),
`tests/e2e/test_protocol_d.py`, `tests/e2e/fixtures/near_duplicates/**`.

Must not touch: `pyproject.toml` files, `uv.lock` (the dependencies are pinned: `openai`, `langfuse`, `pgvector`).

## Frozen signatures

Introduced (committed as stubs):

```python
# models.port
type Vector = tuple[float, ...]
type ModelError = Literal["unavailable", "malformed", "refused"]
type JudgeDatum = UntrustedText | CheckedLine | datetime | tuple[StoryId, ...]
@final @dataclass(frozen=True, slots=True) class PromptRef: name: str; version: str
@final @dataclass(frozen=True, slots=True) class JudgeTask[A: BaseModel]:
    prompt: PromptRef; data: Mapping[str, JudgeDatum]; answer: type[A]
    # construction refuses an `answer` model with a field typed `str` (text must be UntrustedText)
class ModelPort(Protocol):
    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]
    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]     # no tools: by type

# models.openai_compatible
class OpenAICompatibleModels:   # satisfies ModelPort; never sends `tools`; structured output re-validated here
    def __init__(self, *, base_url: str, api_key: SecretStr, judge_model: str, embed_model: str,
                 timeout_seconds: float, tracer: Tracer) -> None

# observability.langfuse
class LangfuseTracer:   # satisfies Tracer
    def __init__(self, *, host: str, public_key: str, secret_key: SecretStr) -> None
    def shutdown(self) -> None

# story_desk.domain.placement (already committed): Sighting | NewStory | AskJudge = PlacementStep;
#   Same | Development | New inside SameStoryAnswer; ModelFailed | NotOffered | LineRefused | IndexKeptMoving
#   = PlacementError; first_step(held_story, nearest, *, max_distance, offer) -> PlacementStep;
#   accept(answer, offered) -> Result[Same | Development | New, NotOffered]
# story_desk.domain.headline: HeadlineAnswer(headline: UntrustedText)
# story_desk.ports: IndexMark; Nearest(found, mark); MeaningIndex.nearest(vector, k) -> Nearest,
#   .put(story_id, vector) -> IndexMark
# story_desk.adapters.repositories: PgVectorIndex(session, *, model)
```

Changed (co-change inside `story_desk`, with every caller and test):

```python
# story_desk.ports
class StoryRepository(Protocol):
    async def save(self, story: Story, judged_at: IndexMark | None) -> Literal["saved", "index-moved"]   # was: -> None
class StoryDeskScope(TransactionScope, Protocol):
    @property
    def index(self) -> MeaningIndex: ...                                                                 # added
# story_desk.app.placers
class JudgedPlacer:                                                                                     # added
    def __init__(self, *, models: ModelPort, units: UnitOfWork[StoryDeskScope], nearest_k: int,
                 max_distance: float, same_story_prompt: PromptRef, headline_prompt: PromptRef) -> None
    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement
# LinkPlacer: deleted
# story_desk.adapters.repositories
SqlStoryDeskScope.__init__(self, session, *, waiting_max_attempts: int, embed_model: str)                # embed_model added
# story_desk.main.StoryDeskSettings, added, all required:
model_base_url: AnyHttpUrl; model_api_key: SecretStr; judge_model: str; embed_model: str
nearest_k: PositiveInt = 5; max_distance: PositiveFloat = 0.35          # placeholders, measured in this slice
tracer: Literal["off", "langfuse"] = "off"; langfuse_host: AnyHttpUrl | None; langfuse_public_key: str | None;
langfuse_secret_key: SecretStr | None    # required together when tracer == "langfuse" (validator)
```

Prompts live in `services/story_desk/src/story_desk/prompts/<name>.v<version>.md`; `PromptRef` names them.

## Rules

- No transaction or lock spans a model call: `JudgedPlacer.place` reads the index in its own short unit of work,
  then embeds and judges outside it.
- `apply` saves with the mark `place` read; `index-moved` returns `Stale` (the intake re-runs `prepare`). On the
  last round before the intake's cap, `place` returns `IndexKeptMoving` and the item parks.
- Every `PlacementError` parks the item (trigger `ANY_ITEM_EVENT`); the reply is 200.
- An answer naming a story it was not offered is `NotOffered`, counted as `malformed`.

## What S1 leaves to solve

`StoryRepository.save` has no version guard, and nothing locks a story: transactions lock by item. Two items that join
one story at once each read version n and each write version n + 1, so one join is lost. S1 cannot reach this, because
each of its stories has one item. S2 must add an optimistic version check (a story is written only over the version it
was read at: SQLAlchemy's `version_id_col`, or `UPDATE ... WHERE version = n`), mapped to `Stale`, so that the intake
runs `prepare` again, with a conformance test of two joins at once.

## Green when

1. Port conformance: `ModelPort` against an in-memory fake **and** `OpenAICompatibleModels` against a stub
   OpenAI-compatible server (`unavailable` on 503 and timeout, `malformed` on schema failure, `refused` on a
   refusal); `MeaningIndex` against the fake and pgvector (Testcontainers); `StoryRepository` against the fake and
   Postgres, with two items that join one story at once: both are its members afterwards.
2. Protocol test (d): the same event twice at once gives one commit and one reply; a sighting and its evidence at
   once place the item once; two near-duplicates from two sources at once make one story.
3. A near-duplicate from a second source joins its story (e2e, recorded pages, stub model).
4. Model gateway signals on `/metrics`: calls by outcome (`ok`, `unavailable`, `malformed`, `refused`).
5. `tests/typing/hard_rules.py` still type-checks; `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

## Steps

| Step | Packages | Green alone when | After |
|---|---|---|---|
| S2.1 Model port | `models`, `observability.langfuse` | green-when 1 (model half) and 4 | S1 |
| S2.2 Meaning placement | `story_desk` | green-when 1 (index half), 2, 3 | S2.1 |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: place items into stories by meaning' -- <owned paths>`
