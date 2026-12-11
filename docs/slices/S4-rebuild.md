# S4 · Rebuild: a copy asks for current state

**Delivers:** interfaces §2 rule 7. Each topic belongs to one service, the one whose records it carries; another
service that keeps those records for itself holds a copy. A copy that is empty at start, or one an operator names
after a restore or a stall past retention, asks on `replays`; the topic's service answers a page at a time
(`replay: true`), each page ending with the next request; a current copy ignores what it already holds. In M1 the copies are
Story desk's (of `items`, which belongs to Sourcing) and the Consumer API's (of `stories`, which belongs to Story
desk).

**After:** S2 and S3 (it edits files they own). **Beside:** D1.

**Packages:** `events`, `persistence`, `sourcing`, `story_desk`, `consumer_api`, `launcher`. This breaks the
one-or-two-package rule on purpose: the shared mechanism is two modules, and each service's part is one repository
method and a few wiring lines. Split per service, no piece is green alone (protocol test e needs every part).

## Owns

`packages/events/src/events/replay.py`, `packages/events/src/events/intake.py`, `packages/persistence/src/persistence/
{ports.py,sqlalchemy/tables.py,sqlalchemy/repositories.py}`, each service's new Alembic revision for
`replay_asks` (Story desk, Consumer API), the `StatePages` adapters and `main.py` wiring in Sourcing and Story desk,
the copy wiring in Story desk's and the Consumer API's `main.py`, `src/launcher/__init__.py`,
`tests/e2e/test_protocol_e.py`, and the hop input-topic values in `compose.yaml` (the hops of Sourcing and Story desk
add `replays`).

## Frozen signatures

Introduced (committed as stubs):

```python
# persistence.ports
class ReplayAsks(Protocol):
    async def pending(self) -> Sequence[tuple[LogicalTopic, Literal["empty-copy", "operator"]]]
    async def request(self, topic: LogicalTopic, reason: Literal["empty-copy", "operator"]) -> None
    async def sent(self, topic: LogicalTopic) -> None
# persistence.sqlalchemy.repositories
class SqlReplayAsks: def __init__(self, session: AsyncSession, tables: SharedTables) -> None
# events.replay
@final @dataclass(frozen=True, slots=True) class StatePage: payloads: tuple[EventPayload, ...]; next_after: str | None
class StatePages[S: TransactionScope](Protocol):
    async def page(self, scope: S, after: str | None, limit: int) -> StatePage
@final class ReplayResponder[S: TransactionScope]:      # EventHandler[ReplayRequested, None, S]
    def __init__(self, owned: Mapping[LogicalTopic, StatePages[S]], emitter: Emitter, *, page_size: int) -> None
```

Changed:

```python
# persistence.sqlalchemy.tables
SharedTables.replay_asks: Table          # added: topic pk, reason, sent, audit columns
# events.replay
@final @dataclass(frozen=True, slots=True)
class CopyOf[S: TransactionScope]:       # added
    topic: LogicalTopic
    owner: ServiceName
    is_empty: Callable[[S], Awaitable[bool]]
# events.intake
Intake.__init__(..., clock: Clock, copies: Sequence[CopyOf[S]] = ())   # added; the scope of a service with
#   copies must expose `asks: ReplayAsks`
# launcher: `request-replay <service> <topic>` records an operator ask (ReplayAsks.request, CommandCause)
# story_desk.ports.HeldItemRepository / consumer_api.ports.ViewRepository: async def is_empty(self) -> bool  # added
```

## Rules

- The ask rides in a reply: apps never write to Kafka. While an ask is pending, the next event the copy handles
  carries a `ReplayRequested` in its stored reply, and `sent` is written in that same transaction. A copy that
  receives no event never asks (cost: a quiet copy waits for its first event).
- A service answers only for its own topics; every other `ReplayRequested` gets an empty 200 reply.
- A page is current state, not history: `ItemSeen` (first sighting per item) and the latest `ItemEvidence` for
  `items`; the latest `StoryChanged` per story for `stories`. A copy applies them by versions and natural keys
  (rule 6), so a current copy changes nothing.
- Page size bounded by count and by bytes (each event under the topic's message limit).

## Green when

1. Protocol test (e): restore the Consumer API's database from an older backup, run `request-replay consumer-api
   stories`; after the replay the view equals the live one (same stories and versions).
2. An empty Story desk database at start asks for `items` on its first handled event and rebuilds its held items.
3. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

## Steps

| Step | Packages | Green alone when | After |
|---|---|---|---|
| S4.1 Mechanism | `persistence` (`ReplayAsks`, table), `events` (`replay`, intake `copies`) | responder paging and the ask with fakes; `SqlReplayAsks` conformance | S2, S3 |
| S4.2 Wiring | `sourcing`, `story_desk`, `consumer_api` (pagers, `is_empty`, migrations, `main.py`), `launcher`, `compose.yaml` hop topics | green-when 1 and 2 | S4.1 |

## Land

`git add -A -- <owned paths> && git commit -m 'feat: rebuild a copy by replay' -- <owned paths>`
