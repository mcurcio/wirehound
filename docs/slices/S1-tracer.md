# S1 · Tracer: a tick becomes a feed entry, end to end

**Delivers:** the thinnest path through the riskiest seam (the hop protocol: stored replies, redelivery,
dead-letter) on real Bento and Kafka. A recorded GitHub Trending page: a tick → `reads` (`ReadDue`, then a
`FetchDue` per new repo) → Sourcing (Fetcher `listing`, `readme`) → `items` → Story desk by link only (headline =
the cleaned title through `check_line`) → `stories` → Consumer API view → `GET /feed.atom`.

**After:** nothing. **Beside:** nothing. Spans every package: the tracer is the one exception to the
one-or-two-package rule.

## Owns

Everything in the repo except the files later slices own (S2, S3, R1, S4, D1 pages list them) and `docs/slices/`.
In particular: `packages/{primitives,checked_line,contracts,events,persistence,observability}/**` (but not
`events/replay.py`, `observability/langfuse.py`), `services/*/**` (but not the S2/S3/S4 modules named on their
pages), `src/launcher/**`, `pipelines/**`, `compose.yaml`, `Dockerfile`, `.dockerignore`, `examples/**`,
`tests/e2e/**` (but not `test_protocol_d.py`, `test_protocol_e.py`), each service's `migrations/**` and its
`alembic.ini`, unit tests beside each package (`packages/*/tests/**`, `services/*/tests/**`).

## Frozen signatures (introduced; all committed as stubs)

```python
# primitives
class Ok[T]: value: T                       # primitives.result (complete)
class Err[E]: error: E
type Result[T, E] = Ok[T] | Err[E]
class Clock(Protocol): def now(self) -> datetime; def new_id(self) -> UUID   # primitives.clock
class SystemClock: ...                      # UTC now; uuid6.uuid7()
class Unavailable(Exception): def __init__(self, dependency: str) -> None    # primitives.errors

# checked_line
@final @dataclass(frozen=True, slots=True, repr=False)
class UntrustedText: _text: str; def untrusted_str(self) -> str; def __repr__(self) -> str
@final class CheckedLine(str): def __new__(cls, value: str, witness: Witness) -> CheckedLine
@final class CheckedLink(str): def __new__(cls, value: str, witness: Witness) -> CheckedLink
MAX_WORDS: Final = 18; MAX_LINK_LENGTH: Final = 2048
type LineRefusal = Literal["empty", "too-long", "link-or-host", "markup", "mention", "directive", "multi-line"]
type LinkRefusal = Literal["not-https", "credentials-or-port", "not-public-host", "bad-characters", "too-long"]
def check_line(raw: UntrustedText) -> Result[CheckedLine, LineRefusal]
def check_link(raw: str) -> Result[CheckedLink, LinkRefusal]

# contracts (data; see the modules for every field)
contracts.ids: Instant, EventId, StoryId, ItemId, SourceId, ReadId, Host, ConsumerName, Url, ExtractorName
contracts.protocol: PROTOCOL_VERSION = "v1"; ServiceName; LogicalTopic = reads|items|stories|replays;
    EventType (7 members); EventPayload(event_type: ClassVar, event_topic: ClassVar, subject() -> str);
    Envelope[D](id, source, type, subject, time, traceparent, replay, data: D); OutgoingEvent(topic, envelope);
    Handled(200, emit) | Unauthorized(401) | NotNow(503, reason) | Never(422, reason) = Reply;
    RenderedReply = NewType(bytes); HopHeader (header names); def render_reply(reply: Handled) -> RenderedReply
contracts.published: Lead(url: CheckedLink, publisher: Host, readable: bool)
contracts.internal.events: Tick, ReadDue, ArticleTarget, ReadmeTarget, FetchDue, ItemSeen, ItemEvidence, Member,
    StoryChanged, ReplayRequested (declared; answered from S4)
contracts.internal.fetch: GitHubRepo; FeedRequest | ListingRequest | ArticleRequest | ReadmeRequest = FetchRequest;
    Entry; EntriesResult | PageResult = FetchResult; RefusedAddress | FetchTimeout | TooLarge | HttpStatus |
    RateLimited | Unparseable = FetchError; FetchOk | FetchFailed = FetchResponse
contracts.catalog: EVENT_PAYLOADS; def payload_model(event_type: EventType) -> type[EventPayload]

# persistence.ports
EventCause | ConsumerCause | CommandCause = Cause; Actor(service, cause).label() -> str
class StoredReplies(Protocol):
    async def get(self, event_id: EventId) -> RenderedReply | None
    async def put(self, event_id: EventId, reply: RenderedReply) -> None      # raises ReplyAlreadyStored
type UpsertResult = Literal["applied", "stale"]
Trigger = NewType("Trigger", str); type ParkResult = Literal["parked", "lost"]
Parked(subject, reason, trigger, attempts, parked_at)
class WaitingWork(Protocol):
    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult
    async def due(self, trigger: Trigger) -> Sequence[Parked]
    async def done(self, subject: str) -> None
class TransactionScope(Protocol): replies: StoredReplies (property)
class UnitOfWork[S: TransactionScope](Protocol):
    async def run[T](self, actor: Actor, work: Callable[[S], Awaitable[T]], *, subject: str | None = None) -> T

# persistence.sqlalchemy
Database(engine, sessions).dispose(); def connect(url: SecretStr, *, pool_size: int = 5) -> Database
AuditMixin (created_at, created_by, updated_at, updated_by); ACTOR_KEY = "actor"
def install_audit_stamping(sessions: async_sessionmaker[AsyncSession]) -> None
VersionedMixin (version); async def upsert_if_newer(session: AsyncSession, row: VersionedMixin) -> UpsertResult
SharedTables(stored_replies, waiting_work); def add_shared_tables(metadata: MetaData) -> SharedTables
SqlStoredReplies(session, tables); SqlWaitingWork(session, tables, *, max_attempts)
SqlUnitOfWork[S](database, scope: Callable[[AsyncSession], S]).run(...)   # pg_advisory_xact_lock on subject
def upgrade_to_head(url: SecretStr, script_location: Path) -> None

# events
MAX_ATTEMPTS: Final = 5
Applied(emit: tuple[OutgoingEvent, ...]); Stale(reason: str)
class EventHandler[D: EventPayload, P, S: TransactionScope](Protocol):
    async def prepare(self, event: Envelope[D], attempt: int) -> P
    async def apply(self, event: Envelope[D], prepared: P, scope: S) -> Applied | Stale
Route[S](payload: type[D], handler: EventHandler[D, P, S])
Emitter(service, clock).emit[C](payload, *, cause: Envelope[C], replay: bool = False) -> OutgoingEvent
Intake[S](*, service, token: SecretStr, routes: Sequence[Route[S]], unit_of_work: UnitOfWork[S], clock: Clock)
    async def receive(self, headers: dict[str, str], body: bytes) -> tuple[int, bytes]
def install[S](app: FastAPI, intake: Intake[S]) -> None
router: POST /v1/events

# observability
type TraceValue = str | int | float | bool
Span(Protocol).set(key, value: TraceValue); .outcome(kind: str); Generation(Span).usage(*, input_tokens, output_tokens)
Tracer(Protocol).span(name, *, traceparent=None, attributes=None); .generation(name, *, prompt, prompt_version, model, attributes=None)
OffTracer; router: GET /metrics, GET /healthz

# sourcing (domain, ports, app, adapters, main): see the modules; S1 implements all of them except
#   feed-kind parsing (S3) and source health (S3): SourceConfig, is_due, read_id_of, next_read_of,
#   plan_sightings, item_id_of, publisher_of, evidence_target, SourceList, FetcherPort, ReadRepository
#   (status, record), ItemRepository (find, add_sighting, save_evidence), SourcingScope, TickHandler,
#   ReadDueHandler, FetchDueHandler, FileSourceList, load_source_list, SourceListError, HttpFetcher,
#   SqlReadRepository, SqlItemRepository, SqlSourcingScope, SourcingSettings, create_app
# fetcher (S1 part): FetchLimits; Page, PageClient, EntriesParser, PageText, TextExtractor;
#   FetchUseCase (listing, readme); GuardedPageClient WITHOUT the address check (limits only; S3 adds the guard);
#   GitHubTrendingListing, GitHubReadme; router POST /v1/fetch; FetcherSettings, create_app
# story_desk (S1 part): Story, found, sighted, as_event; PlacementStep (Sighting | NewStory | AskJudge),
#   PlacementError; first_step (link step); cleaned_title, ANY_ITEM_EVENT; HeldItemRepository (hold_sighting,
#   hold_evidence, ready); StoryRepository (story_of_item, get, save(story) -> None); Placement, Placer;
#   StoryDeskScope (replies, held, stories, waiting); NotReady | HeldSighting | Placement = Plan;
#   ItemSeenHandler, ItemEvidenceHandler (placer, units, emitter, clock); LinkPlacer; SqlHeldItems, SqlStories,
#   SqlStoryDeskScope(session, *, waiting_max_attempts); StoryDeskSettings (database_url, hop_token,
#   waiting_max_attempts); create_app
# consumer_api: ViewStory, in_feed, FEED_LIMIT; Scope, Consumer; ETag, FeedPage(stories, etag);
#   ViewRepository (apply_story, feed); ConsumerDirectory.by_basic; FeedRenderer.render; ConsumerApiScope;
#   StoryChangedHandler; FeedDocument | NotModified; FeedQuery.feed(consumer, if_none_match);
#   router GET /feed.atom (HTTP Basic, If-None-Match → 304); FeedgenAtom; ConsumerCredential,
#   ConfiguredConsumers; SqlView, SqlConsumerApiScope; ConsumerApiSettings; create_app
# launcher: main(argv) -> int with `serve`, `migrate`, `check-sources` (not `request-replay`: S4)
```

## Decisions this page makes (parked on the design pages)

- **Subject order** (rule 3): `UnitOfWork.run(..., subject=ce_subject)` takes `pg_advisory_xact_lock` on a 64-bit
  hash of the subject; one subject's transactions never interleave, events of different subjects run in parallel.
- **Two-phase handlers:** `prepare` (reads, at most one outside call, no transaction) then `apply` (inside the
  locked transaction, with the stored reply). `apply` returns `Stale` when what `prepare` read has moved; the
  intake re-runs both, at most `MAX_ATTEMPTS`, then 503.
- **Stored reply:** the exact response bytes (`RenderedReply`), inserted in `apply`'s transaction; a unique
  violation rolls back and the intake returns the first reply.
- **Clock:** one tick a minute (`clock.v1.yaml`); a source is due at a slot whose epoch minutes divide by its
  `every_minutes`.
- **Read once:** `ReadRepository.status` is read-only and `record` inserts on the natural key, so a crash between
  them re-reads instead of losing the read (erratum E2).
- **Fetch failures park** (WaitingWork moves into S1: protocol test a needs resumed work): a `FetchDue` whose fetch
  fails parks the item with trigger `next_read_of(source)`; the next `ReadDue` of that source resumes it as a new
  `FetchDue` in its own stored reply.
- **Feed ETag** is S1's (moved from S4): conditional GET is part of serving the feed S1 builds (RFC 9110
  `If-None-Match` → 304), and moving it keeps S4 out of the Consumer API's route.
- **Source list:** YAML (`sources:` list), parsed with line marks, checked at start and by `check-sources`.
- **Bento image:** pinned once, in `pipelines/BENTO_IMAGE` (tag and digest); compose, the e2e tests and CI read it.
- **Unknown type:** 503 `unknown-type`. M1 has no retired types, so the "old type skipped" branch of rule 8 has
  nothing to skip yet; do not build it.

## Green when

1. First read of the recorded Trending page: 1 `listing` call and 25 `readme` calls, each its own HTTP call to the
   Fetcher, none timed out; the feed has one entry per repo, each titled by a checked line and linked to the repo.
2. Second read (next due slot, same recorded page): 1 `listing` call, 0 `readme` calls; the feed holds the same
   entries (same ids, titles and links, one per repo). Entries' `updated` and the `ETag` do change, because every
   sighting moves `last_seen` (erratum E7); the test asserts the entry set, not the bytes.
3. Protocol tests (compose, real Bento, `apache/kafka` with SCRAM over TLS, pgvector Postgres) a, b, c and f pass
   (below).
4. `bento lint` and `bento test` pass on both pipeline files; the hop tests cover: a reply becomes keyed messages
   with `ce_*` headers; a 503, a 401 and a call error are refused (never written); a 422 goes to `dead-letter`
   with its reason; an empty reply is acknowledged.
5. Confirmed and written into the hop file's header comment: `kafka_franz` commits an offset only after the output
   confirms every message of the batch derived from it, and a message the pipeline deletes (an empty reply) is
   acknowledged.
6. Unit tests: `check_line`, `check_link` (Hypothesis properties: idempotent on their own output, never accept a
   line break, a URL, markup); every handler with in-memory fakes of its ports; the source-list loader's line
   numbers; port conformance for `StoredReplies`, `WaitingWork`, `UnitOfWork` (audit stamping, subject lock) and
   `upsert_if_newer` against the fake **and** Postgres (Testcontainers).
7. Liveness signals of the stages S1 builds (tech §10): handled events per type and outcome and last-handled time
   per topic (intake); waiting work count, oldest age, lost (persistence); fetches by result kind (Fetcher);
   feed last fetched (Consumer API). Each appears on `/metrics` in a test.
8. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` pass; `tests/typing/hard_rules.py` still type-checks.

## Protocol tests and their mutation probes

Each test lives in `tests/e2e/` and runs on `compose.yaml` under Testcontainers. Each probe is a one-line change the
verifier makes; the named test must go red, then the change is reverted.

| Test | Scenario | Mutation probe (must turn it red) |
|---|---|---|
| (a) `test_protocol_a.py` | Park a README fetch (fixture answers 500 once), then kill Bento right after Sourcing commits the next `ReadDue` of that source (whose reply resumes the parked `FetchDue`). On restart the `ReadDue` comes again, the reply is the same bytes, and the resumed `FetchDue` (then the item's evidence and its story) arrives. | `events.intake`: write the stored reply in its own transaction after the work commits (or skip `put`): the repeat builds a new reply without the resumed `FetchDue`, the story never arrives. |
| (b) `test_protocol_b.py` | Kill the Sourcing app mid-`apply` of a `ReadDue` (fault hook before commit). The `ReadDue` comes again; each item has exactly one sighting for that read and one `ItemSeen` on `items`. | `SqlItemRepository.add_sighting`: insert without the `(item_id, read_id)` natural key (plain insert, no conflict target): two sightings and two `ItemSeen`. |
| (c) `test_protocol_c.py` | Stop Kafka for longer than any client retry while a read's reply is in flight; restart. Every event of the reply is on its topic once the broker returns; none skipped (the input offset did not move). | `hop.v1.yaml`: replace the redeliver case's `reject` output with `drop: {}`: the input is acknowledged without its reply, events are missing. |
| (f) `test_protocol_f.py` | Produce an `ItemSeen` whose `link` fails `check_link` onto `items`, followed by a valid one. The invalid one lands on `dead-letter` with a reason; the valid one is placed (the partition moved on). | `events.intake`: answer a schema failure with 503 instead of 422: the partition stalls, the valid event is never placed. |

Unit-level probes for the green-when list (the verifier picks): `CheckedLine.__new__` without the witness check
(the hard-rules file goes red); `upsert_if_newer` without the version comparison (a stale `StoryChanged` overwrites
the view: conformance red); `UnitOfWork.run` without the advisory lock (a concurrent sighting and evidence for one
item place it twice: handler conformance red).

## Beads (compile units, in order; each green alone, each under the per-bead ceiling)

| Bead | Packages | Green alone when | After |
|---|---|---|---|
| S1.1 Values | `primitives` (clock), `checked_line`, `contracts` | `check_line`/`check_link` properties; `subject()` per payload; `render_reply` round-trips; catalog totality | — |
| S1.2 Plumbing | `persistence`, `events`, `observability` (core) | conformance of `StoredReplies`, `WaitingWork`, `UnitOfWork`, `upsert_if_newer` on fakes and Postgres; `Intake.receive` table of cases (401, 503 ×3, 422, repeat, `Stale` loop, `ReplyAlreadyStored`) with fake handlers | S1.1 |
| S1.3a Reading | `sourcing`, `fetcher` (listing, readme) | every handler with fakes; source-list loader; Fetcher route on recorded pages; Alembic revision | S1.2 |
| S1.3b Placing and serving | `story_desk` (link), `consumer_api` | handlers with fakes; feed rendering against RFC 4287 and `ETag`/304; Alembic revisions | S1.2; beside S1.3a (disjoint) |
| S1.4 Edge | `launcher`, `pipelines`, `compose.yaml`, `Dockerfile`, `examples/`, `tests/e2e/` | `bento lint`/`bento test`; green-when 1-5; protocol tests a, b, c, f | S1.3a, S1.3b |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: tracer from a tick to the Atom feed' -- <owned paths>`
