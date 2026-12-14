# S1 · Tracer: a tick becomes a feed entry, end to end

**Delivers:** the thinnest path through the riskiest seam (the hop protocol: stored replies, redelivery,
dead-letter) on real Bento and Kafka. A recorded GitHub Trending page: a tick → `reads` (`ReadDue`, then a
`FetchDue` per new repo) → Sourcing (Fetcher `listing`, `readme`) → `items` → Story desk by link only (headline =
the cleaned title through `check_line`) → `stories` → Consumer API view → `GET /feed.atom`.

**After:** nothing. **Beside:** nothing. Spans every package: the tracer is the one exception to the
one-or-two-package rule.

**Status:** built. The page describes the code as it stands; the later slices build on these signatures.

## Owns

Everything in the repo except the files later slices own (S2, S3, R1, S4, D1 pages list them) and `docs/slices/`.
In particular: `packages/{primitives,checked_line,contracts,events,persistence,observability}/**` (but not
`observability/langfuse.py`), `services/*/**` (but not the S2/S3 modules named on their
pages), `src/launcher/**`, `pipelines/**`, `compose.yaml`, `Dockerfile`, `.dockerignore`, `examples/**`,
`tests/e2e/**` (but not `test_protocol_d.py`), each service's `migrations/**`, unit tests beside
each package (`packages/*/tests/**`, `services/*/tests/**`).

## Frozen signatures (introduced)

```python
# primitives
class Ok[T]: value: T                       # primitives.result (complete)
class Err[E]: error: E
type Result[T, E] = Ok[T] | Err[E]
class Clock(Protocol): def now(self) -> datetime; def new_id(self) -> UUID   # primitives.clock
class SystemClock: ...                      # primitives.system_clock: UTC now; uuid6.uuid7()
class Unavailable(Exception): def __init__(self, dependency: str) -> None    # primitives.errors
class UnusableFile(Exception)               # primitives.errors: SourceListError and ConsumersFileError are ones;
                                            #   the launcher prints the message alone

# checked_line
@final @dataclass(frozen=True, slots=True, repr=False)
class UntrustedText: _text: str; def untrusted_str(self) -> str; def __repr__(self) -> str
def storable(text: str) -> str              # checked_line.untrusted: without the characters no record can hold
@final class CheckedLine(str): def __new__(cls, value: str, witness: Witness) -> CheckedLine
@final class CheckedLink(str): def __new__(cls, value: str, witness: Witness) -> CheckedLink
MAX_WORDS: Final = 18; MAX_LINK_LENGTH: Final = 2048
type LineRefusal = Literal["empty", "too-long", "link-or-host", "markup", "mention", "directive", "multi-line"]
type LinkRefusal = Literal["not-https", "credentials-or-port", "not-public-host", "bad-characters", "too-long"]
def check_line(raw: UntrustedText) -> Result[CheckedLine, LineRefusal]
def check_link(raw: str) -> Result[CheckedLink, LinkRefusal]

# contracts (data; see the modules for every field)
contracts.ids: Instant, EventId, StoryId, ItemId, SourceId, ReadId, Host, ConsumerName, Url, ExtractorName
contracts.protocol: PROTOCOL_VERSION = "v1"; ServiceName (a checked form, no list); LogicalTopic =
    reads|items|stories; EventType (6 members);
    EventPayload(event_type: ClassVar, event_topic: ClassVar, subject() -> str);
    Envelope[D](id, source, type, subject, time, traceparent, data: SerializeAsAny[D]), refused when its
    subject is not its payload's own; OutgoingEvent(topic, envelope);
    Handled(200, emit) | Unauthorized(401) | NotNow(503, reason) | Never(422, reason) = Reply;
    RenderedReply = NewType(bytes); HopHeader (header names); def render_reply(reply: Handled) -> RenderedReply
contracts.published: Lead(url: CheckedLink, publisher: Host, readable: bool)
contracts.internal.events: Tick, ReadDue, ArticleTarget, ReadmeTarget, FetchDue, ItemSeen(.., title, excerpt),
    SourceTitle(source_id, title, since: the revision that brought it);
    ItemEvidence(.., revision: from 1, +1 each time the address says something different; source_titles: one per
    source, the newest first; title, title_since, text, readable: the page's),
    Member(.., revision, readable, link),
    StoryChanged(.., summary: up to MAX_SUMMARY_LINES, written from S2)
contracts._wire.WireModel: a field the reader does not know is ignored, nested ones too; a later field is optional
contracts.internal.fetch: GitHubRepo; FeedRequest | ListingRequest | ArticleRequest | ReadmeRequest = FetchRequest;
    Entry(.., excerpt); EntriesResult | PageResult = FetchResult; FetchTimeout | TooLarge | HttpStatus |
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
def restamped(statement: PostgresInsert) -> dict[str, ColumnElement[object]]   # for an ON CONFLICT DO UPDATE's `set_`
VersionedMixin (version); async def upsert_if_newer(session: AsyncSession, row: VersionedMixin) -> UpsertResult
SharedTables(stored_replies, waiting_work); def add_shared_tables(metadata: MetaData) -> SharedTables
SqlStoredReplies(session, tables); SqlWaitingWork(session, tables, *, max_attempts)
SqlUnitOfWork[S](database, scope: Callable[[AsyncSession], S]).run(...)   # pg_advisory_xact_lock on subject
def upgrade_to_head(url: SecretStr, script_location: Path) -> None       # hands Alembic an open connection
def run_revisions(metadata: MetaData) -> None                            # the whole of a service's migrations/env.py
def prune_stored_replies(url: SecretStr, tables: SharedTables, *, older_than: timedelta) -> int
def rechecked[T](record: str, read: Callable[[], T]) -> T | None       # None: a value in it no longer passes its check
WaitingWorkMetrics(database, tables): async def refresh(self) -> None    # the waiting-work gauges, read at each scrape
# persistence.testing (for tests): memory (the ports in memory, ManualClock), postgres.fresh_database

# events
MAX_ATTEMPTS: Final = 5
Applied(emit: tuple[OutgoingEvent, ...]); Stale(reason: str)
class EventHandler[D: EventPayload, P, S: TransactionScope](Protocol):
    async def prepare(self, event: Envelope[D], attempt: int) -> P
    async def apply(self, event: Envelope[D], prepared: P, scope: S) -> Applied | Stale
Delivery[S](Protocol): event_id, subject (properties); async def prepare(self, attempt) -> its `apply`, given a scope
Route[S](payload: type[D], handler: EventHandler[D, P, S]); def decode(self, headers, body) -> Delivery[S]
Emitter(service, clock).emit[C](payload, *, cause: Envelope[C]) -> OutgoingEvent
HopToken: a SecretStr that is not empty, for a service's settings
Intake[S](*, service, token: SecretStr, routes: Sequence[Route[S]], unit_of_work: UnitOfWork[S], clock: Clock)
    async def receive(self, headers: dict[str, str], body: bytes) -> tuple[int, bytes]
    def authorized(self, headers: dict[str, str]) -> bool       # asked first: a stranger's body is never read
def install[S](app: FastAPI, intake: Intake[S]) -> None
router: POST /v1/events                     # not in the OpenAPI document: only the hop calls it

# observability
type TraceValue = str | int | float | bool
Span(Protocol).set(key, value: TraceValue); .outcome(kind: str); Generation(Span).usage(*, input_tokens, output_tokens)
Tracer(Protocol).span(name, *, traceparent=None, attributes=None); .generation(name, *, prompt, prompt_version, model, attributes=None)
OffTracer; router: GET /metrics, GET /healthz
# (S2 replaced Tracer, Span, Generation and OffTracer with observability.tracing; see S2-meaning.md)
type Refresh = Callable[[], Awaitable[None]]; def refresh_on_scrape(app: FastAPI, refresh: Refresh) -> None

# sourcing (domain, ports, app, adapters, main): see the modules; S1 implements all of them except
#   feed-kind parsing (S3): SourceConfig, is_due, read_id_of, next_read_of,
#   plan_sightings, item_id_of, publisher_of, evidence_target, SourceList, FetcherPort, ReadRepository
#   (status, record), ItemRepository (find, add_sighting, save_evidence), SourcingScope, TickHandler,
#   ReadDueHandler, FetchDueHandler, FileSourceList, load_source_list, SourceListError, HttpFetcher,
#   SqlReadRepository, SqlItemRepository, SqlSourcingScope, SourcingSettings, create_app.
#   ReadDueHandler(sources, fetcher, units, emitter, clock): its `prepare` asks `status` in a unit of work of its own.
#   EntryRefusal has "over-limit": of a read, the first MAX_ENTRIES_PER_READ entries are looked at; and "repeated": an
#     entry with the address of one before it in the read, dropped whole.
#   kept_text(text, *, max_bytes): outside text as evidence holds it.
#   PageSaid(title, text, readable), PageSaid.of(page: PageResult); Called(source_id, first, now);
#   Evidence(revision, page, title_since, source_titles);
#     revision_of(page, called: Sequence[Called], held: Evidence | None) -> Evidence | None
#     ItemRepository.save_evidence(item_id, page) -> Evidence | None
#   load_source_list refuses `feed` sources and every link rule but `repo`, until S3
#   HttpFetcher answers `too-large` for an answer of the Fetcher's over MAX_ANSWER_BYTES
# fetcher (S1 part): FetchLimits(max_bytes, timeout_seconds, max_redirects, parse_seconds, parse_memory_bytes);
#   Page, PageClient, EntriesParser, PageText, TextExtractor;
#   Isolation: async def run[T](self, read: Callable[[Page], Result[T, Unparseable]], page: Page, answer: type[T])
#     -> Result[T, Unparseable]; a failure that is not the page's raises Unavailable, which the route answers with 503;
#   SeparateProcess(*, limits: FetchLimits, at_once: int): the Isolation in use, each page parsed in a process of its
#     own that answers in JSON; start() (reads nothing once, so a machine without processes stops the start), close();
#   FetchUseCase(*, client, feeds, listings, articles, readmes, isolation) (listing, readme);
#   HttpPageClient(*, limits, user_agent): the limits, and no address check (the operator's network decides what the
#   Fetcher can reach); GitHubTrendingListing, GitHubReadme; router POST /v1/fetch; FetcherSettings, create_app
# story_desk (S1 part): story_id_of(item_id, revision, *, held), text_arrival(held: Member, arrived: ItemEvidence, *,
#   told_apart), STORY_NAMESPACE (identity); Story, next_version(held, now),
#   found(item, lead, headline, seen, follows, *, held, now), sighted(.., *, now), as_event;
#   PlacementStep (Sighting | NewStory | AskJudge),
#   PlacementError; first_step (link step); cleaned_title, ANY_ITEM_EVENT; HeldItemRepository (hold_sighting,
#   hold_evidence, ready(item_id, *, arriving=None): `arriving` is the event in hand, counted as if held);
#   ReadyItem(sighting, evidence, last_sighted_at), its `title`, ReadyItem.of(sightings, evidence);
#   titles: titles_since(evidence), newest_title(evidence): the page's and every source's, the newest first;
#   (S2 replaced Placer and LinkPlacer with the sameness judge and app/placing.py; see S2-meaning.md)
#   versions: Version, versions_named(title), titles_of(evidence), told_apart(story, arrived: ItemEvidence);
#   StoryRepository (story_of_item, get, save(story) -> None); Placement, Placer;
#   StoryDeskScope (replies, held, stories, waiting); NotReady | HeldSighting | Placement = Plan;
#   ItemSeenHandler, ItemEvidenceHandler (placer, units, emitter, clock); LinkPlacer; SqlHeldItems, SqlStories,
#   SqlStoryDeskScope(session, *, waiting_max_attempts); StoryDeskSettings (database_url, hop_token,
#   waiting_max_attempts); create_app
# consumer_api: ViewStory, in_feed, FEED_LIMIT; Scope, Consumer; ETag;
#   FeedPage(stories, etag), FeedPage.of(stories), FeedPage.document_etag(renderer) -> ETag;
#   ViewRepository (apply_story, feed); ConsumerDirectory.by_basic; FeedRenderer (fingerprint -> str, render);
#   ConsumerApiScope; StoryChangedHandler; FeedDocument | NotModified;
#   FeedQuery.feed(consumer, if_none_match: str | None), which takes the header's value as it came;
#   router GET /feed.atom (HTTP Basic, If-None-Match → 304), install(app, *, query, directory, clock);
#   FeedgenAtom; ConsumerCredential,
#   ConfiguredConsumers; SqlView, SqlConsumerApiScope; ConsumerApiSettings; create_app
# launcher: main(argv) -> int with `serve`, `migrate`, `prune-replies`, `check-sources`
```

## Decisions this page makes

- **A story's id** is a UUIDv5 of the item that founded it. An item's first story has one id whichever of its texts
  founded it, because that depends on timing: events of one item are handled side by side, and an item can wait until a
  newer text has replaced the first. Only a later story, of an address that changed for good (S2), is named by its
  revision too.
- **What an address says** is the title and the text of its page, and the title each source gives it. Sourcing notices
  that one of them is different, which is the next revision, and never asks what it means: whether that is news is Story
  desk's. A source's title is compared with the one the same source gave before, never with another source's, and
  in the order of its reads; a read that gives none says nothing. A page that cannot be read changes nothing by itself:
  its title is often its sign-in wall's, and the text held before stays. The event carries the page's title and every
  source's, each with the revision that brought it: whoever handles only the newest revision misses none of them.
- **A member** is a row per story and item, with the revision the story holds and whether that was a text; a revision
  is in one story at most.
- **A story's version** is the clock in milliseconds, or one more than the last when that is higher: above whatever a
  consumer holds, also after Story desk's database was restored.
- **Subject order** (events of one subject are applied one after another): `UnitOfWork.run(..., subject=ce_subject)`
  takes `pg_advisory_xact_lock` on a 64-bit hash of the subject; one subject's transactions never interleave, events of
  different subjects run in parallel.
- **Two-phase handlers:** `prepare` (reads, at most one outside call, no transaction) then `apply` (inside the
  locked transaction, with the stored reply). `apply` returns `Stale` when what `prepare` read has moved; the
  intake re-runs both, at most `MAX_ATTEMPTS`, then 503.
- **Stored reply:** the exact response bytes (`RenderedReply`), inserted in `apply`'s transaction; a unique
  violation rolls back and the intake returns the first reply.
- **Clock:** one tick a minute (`clock.v1.yaml`); a source is due at a slot whose epoch minutes divide by its
  `every_minutes`.
- **Read once:** `ReadRepository.status` is read-only and `record` inserts on the natural key, so a crash between
  them re-reads instead of losing the read.
- **Fetch failures park** (WaitingWork moves into S1: protocol test a needs resumed work): a `FetchDue` whose fetch
  fails parks the item with trigger `next_read_of(source)`; the next `ReadDue` of that source resumes it as a new
  `FetchDue` in its own stored reply.
- **A site that gives no answer** (no such name, a refused or cut connection, a bad certificate) is a fetch failure like
  any other, of the kind `timeout`: raised instead, one dead site would stall its partition.
- **Stored replies are forgotten by command:** `prune-replies <service> --older-than-days <n>`, never by a timer. `n`
  has to exceed the time Kafka may keep an event of the service's input topics: `retention.ms` and `segment.ms`
  together, 14 days by Kafka's defaults.
- **The feed's order and `updated`** follow a story's first sighting, because nothing it shows of a story changes in this
  slice. Story desk keeps when a story was last seen and publishes nothing for it.
- **Feed ETag** is S1's: conditional GET is part of serving the feed S1 builds (RFC 9110
  `If-None-Match` → 304). The validator covers the stories and
  the way they are written (`fingerprint`), so a retitled feed is a new document.
- **Source list:** YAML (`sources:` list), parsed with line marks, checked at start and by `check-sources`.
- **Migrations:** revisions are written by hand, and there is no `alembic.ini`: `migrate` hands Alembic an open
  connection, so the database's URL never passes through its configuration.
- **Bento image:** pinned once, in `pipelines/BENTO_IMAGE` (tag and digest); compose, the e2e tests and CI read it.
- **Unknown type:** 503 `unknown-type`. A type that was retired is to be skipped instead, but M1 has
  retired none, so there is nothing to skip yet; do not build it.

## Green when

1. First read of the recorded Trending page: 1 `listing` call and 25 `readme` calls, each its own HTTP call to the
   Fetcher, none timed out; the feed has one entry per repo, each titled by a checked line and linked to the repo.
2. Second read (next due slot, same recorded page): 1 `listing` call, 0 `readme` calls; the feed holds the same
   entries (same ids, titles and links, one per repo), and the same bytes: a sighting publishes nothing.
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
7. Liveness signals of the stages S1 builds: handled events per type and outcome and last-handled time
   per topic (intake); waiting work count, oldest age, lost (persistence); fetches by result kind (Fetcher);
   feed last fetched (Consumer API). Each appears on `/metrics` in a test.
8. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` pass; `tests/typing/hard_rules.py` still type-checks.

## Protocol tests and their mutation probes

Each test lives in `tests/e2e/` and runs on `compose.yaml`, with `tests/e2e/compose.yaml` over it, under Testcontainers.
Each probe is a small change made by hand to check the test: the named test must go red, then the change is reverted.

| Test | Scenario | Mutation probe (must turn it red) |
|---|---|---|
| (a) `test_protocol_a.py` | Park a README fetch (fixture answers 500 once), then hold Sourcing at the moment it stores its reply to the next `ReadDue` of that source (whose reply resumes the parked `FetchDue`): the read is not visible yet either. Let it commit, and kill Bento before it has the reply. On restart the `ReadDue` comes again, the reply is the same bytes, and the resumed `FetchDue` (then the item's evidence and its story) arrives. | `events.intake`: write the stored reply in its own transaction after the work commits (or skip `put`): the repeat builds a new reply without the resumed `FetchDue`, the story never arrives. |
| (b) `test_protocol_b.py` | Kill the Sourcing app mid-`apply` of a `ReadDue` (a lock held by the test stops it before its commit). The `ReadDue` comes again; each item has exactly one sighting for that read and one `ItemSeen` on `items`. | `events.intake`: the reply stored in a transaction of its own, after the work's: the read is held without its reply, so the repeat answers with nothing and no `ItemSeen` arrives. (The `(item_id, read_id)` natural key cannot turn this test red: the crash rolls the first sighting back. The unit test `test_a_sighting_another_event_stored_is_not_sent_again` in `services/sourcing/tests/test_handlers.py` covers it.) |
| (c) `test_protocol_c.py` | Stop Kafka for longer than any client retry while a read's reply is in flight, and kill Sourcing meanwhile, so that the hop refuses the event once; restart both. Every event of the reply is on its topic once the broker returns; none skipped (the input offset did not move). | `hop.v1.yaml`: replace the redeliver case's `reject` output with `drop: {}`: the input is acknowledged without its reply, events are missing. |
| (f) `test_protocol_f.py` | Produce nine `ItemSeen` whose `link` fails `check_link` onto one partition of `items` (one more than the hop's `checkpoint_limit` lets run at once), followed by a valid one. The invalid ones land on `dead-letter` with a reason; the valid one is placed (the partition moved on). | `events.intake`: answer a schema failure with 503 instead of 422: the partition stalls, the valid event is never placed. |

Unit-level probes for the green-when list: `CheckedLine.__new__` without the witness check
(the hard-rules file goes red); `upsert_if_newer` without the version comparison (a stale `StoryChanged` overwrites
the view: conformance red); `UnitOfWork.run` without the advisory lock (a concurrent sighting and evidence for one
item place it twice: handler conformance red).

## Steps (in order; each compiles and is green alone)

| Step | Packages | Green alone when | After |
|---|---|---|---|
| S1.1 Values | `primitives` (clock), `checked_line`, `contracts` | `check_line`/`check_link` properties; `subject()` per payload; `render_reply` round-trips; catalog totality | — |
| S1.2 Plumbing | `persistence`, `events`, `observability` (core) | conformance of `StoredReplies`, `WaitingWork`, `UnitOfWork`, `upsert_if_newer` on fakes and Postgres; `Intake.receive` table of cases (401, 503 ×3, 422, repeat, `Stale` loop, `ReplyAlreadyStored`) with fake handlers | S1.1 |
| S1.3a Reading | `sourcing`, `fetcher` (listing, readme) | every handler with fakes; source-list loader; Fetcher route on recorded pages; Alembic revision | S1.2 |
| S1.3b Placing and serving | `story_desk` (link), `consumer_api` | handlers with fakes; feed rendering against RFC 4287 and `ETag`/304; Alembic revisions | S1.2; beside S1.3a (disjoint) |
| S1.4 Edge | `launcher`, `pipelines`, `compose.yaml`, `Dockerfile`, `examples/`, `tests/e2e/` | `bento lint`/`bento test`; green-when 1-5; protocol tests a, b, c, f | S1.3a, S1.3b |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: tracer from a tick to the Atom feed' -- <owned paths>`
