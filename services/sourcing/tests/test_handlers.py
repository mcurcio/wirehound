"""Every handler through the real intake, on fakes of Sourcing's ports and again on its Postgres repositories (with
the schema its revisions build): one set of behaviour holds for both."""

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Final, Literal
from uuid import UUID

import pytest
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy import text as sql

import sourcing
from checked_line.untrusted import UntrustedText
from contracts.catalog import payload_model
from contracts.ids import EventId, ItemId, ReadId, SourceId, Url
from contracts.internal.events import (
    ArticleRendered,
    ArticleTarget,
    FetchDue,
    ItemEvidence,
    ItemSeen,
    ReadDue,
    ReadmeTarget,
    SourceTitle,
    Tick,
)
from contracts.internal.fetch import (
    EntriesResult,
    Entry,
    FeedRequest,
    FetchError,
    FetchRequest,
    FetchResult,
    FetchTimeout,
    GitHubRepo,
    HttpStatus,
    ListingRequest,
    PageResult,
    PreviewRefusal,
    ReadmeRequest,
)
from contracts.protocol import EventPayload
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake
from persistence.ports import Actor, EventCause, Outbox, StoredReplies, UnitOfWork, WaitingWork
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.memory import (
    _WAITING,
    InMemoryOutbox,
    InMemoryStoredReplies,
    InMemoryUnitOfWork,
    InMemoryWaitingWork,
    ManualClock,
    MemoryDatabase,
    MemoryTransaction,
    Table,
)
from persistence.testing.postgres import fresh_database
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result
from sourcing.adapters.repositories import SqlSourcingScope
from sourcing.adapters.source_file import FileSourceList
from sourcing.adapters.tables import EvidenceRow, ItemRow, ReadRow, SightingRow
from sourcing.app.handlers import OUTBOX_BATCH, FetchDueHandler, ReadDueHandler, TickHandler
from sourcing.app.republish import republish_articles
from sourcing.domain.items import MAX_TEXT_BYTES, Called, Evidence, PageSaid, revision_of
from sourcing.domain.sources import SourceConfig, next_read_of, period_of, read_id_of
from sourcing.ports import HeldArticle, ReadFailed, ReadSucceeded, SourcingScope, StoredItem

pytestmark = pytest.mark.anyio

MIGRATIONS: Final = Path(sourcing.__file__).parent / "migrations"
NOW: Final = datetime(2026, 1, 2, 3, 0, 20, tzinfo=UTC)
SLOT: Final = datetime(2026, 1, 2, 3, 0, tzinfo=UTC)
TOKEN: Final = secrets.token_urlsafe(24)
MAX_ATTEMPTS: Final = 2
REPOS: Final = SourceConfig(
    id=SourceId("repos"),
    url=Url("https://github.com/trending"),
    kind="listing",
    extractor="github-trending",
    link="repo",
    every_minutes=60,
)
OTHERS: Final = REPOS.model_copy(update={"id": SourceId("others"), "every_minutes": 7})
FEED: Final = SourceConfig(
    id=SourceId("feed"), url=Url("https://news.example.com/feed"), kind="feed", link="entry", every_minutes=30
)


READS: Final = Table[ReadId, tuple[SourceId, ReadSucceeded | ReadFailed]]("reads")
ITEMS: Final = Table[ItemId, StoredItem]("items")
SIGHTINGS: Final = Table[tuple[ItemId, ReadId], ItemSeen]("sightings")
EVIDENCE: Final = Table[ItemId, Evidence]("evidence")


class MemoryReads:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._reads = transaction.rows(READS)

    async def status(self, read_id: ReadId) -> Literal["new", "held"]:
        return "new" if self._reads.get(read_id) is None else "held"

    async def record(
        self, read_id: ReadId, source_id: SourceId, outcome: ReadSucceeded | ReadFailed
    ) -> Literal["recorded", "held"]:
        if self._reads.get(read_id) is not None:
            return "held"
        self._reads.insert(read_id, (source_id, outcome))
        return "recorded"


class MemoryItems:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._items = transaction.rows(ITEMS)
        self._sightings = transaction.rows(SIGHTINGS)
        self._evidence = transaction.rows(EVIDENCE)
        self._reads = transaction.rows(READS)
        self._waiting = transaction.rows(_WAITING)  # the same rows as the scope's waiting work

    async def find(self, item_id: ItemId) -> StoredItem | None:
        return self._items.get(item_id)

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "returned", "again", "held"]:
        key = (sighting.item_id, sighting.read_id)
        if self._sightings.get(key) is not None:
            return "held"
        earlier = [held.row for (item_id, _), held in self._sightings.items() if item_id == sighting.item_id]
        self._sightings.insert(key, sighting)
        if self._items.get(sighting.item_id) is not None:
            return "returned" if self._renamed(sighting, earlier) or not self._shown_before(sighting) else "again"
        self._items.insert(
            sighting.item_id,
            StoredItem(sighting.item_id, sighting.link, sighting.source_id, sighting.publisher),
        )
        return "first"

    @staticmethod
    def _renamed(sighting: ItemSeen, earlier: list[ItemSeen]) -> bool:
        none = UntrustedText("")
        mine = [each for each in earlier if each.source_id == sighting.source_id and each.read_id < sighting.read_id]
        named = [each for each in mine if each.title != none] or mine
        last = max(named, key=lambda each: each.read_id, default=None)
        return last is not None and sighting.title not in (none, last.title)

    def _shown_before(self, sighting: ItemSeen) -> bool:
        last_good: dict[SourceId, ReadId] = {}
        for read_id, held in self._reads.items():
            source_id, outcome = held.row
            late = source_id == sighting.source_id and read_id >= sighting.read_id
            if isinstance(outcome, ReadSucceeded) and not late:
                last_good[source_id] = max(read_id, last_good.get(source_id, read_id))
        return any(self._sightings.get((sighting.item_id, read_id)) is not None for read_id in last_good.values())

    async def take_over(self, item_id: ItemId, source_id: SourceId) -> None:
        held, parked = self._items.get(item_id), self._waiting.get(item_id)
        assert held is not None
        self._items.put(item_id, replace(held, source_id=source_id))
        if parked is not None:
            self._waiting.put(item_id, replace(parked, trigger=next_read_of(source_id)))

    async def save_evidence(self, item_id: ItemId, page: PageSaid) -> Evidence | None:
        seen = [held.row for (each, _), held in self._sightings.items() if each == item_id]
        of_source: dict[SourceId, list[ItemSeen]] = {}
        for sighting in sorted(seen, key=lambda sighting: sighting.read_id):
            of_source.setdefault(sighting.source_id, []).append(sighting)
        named = [[each for each in all_ if each.title != UntrustedText("")] or all_ for all_ in of_source.values()]
        named.sort(key=lambda sightings: (sightings[-1].sighted_at, sightings[-1].source_id), reverse=True)
        called = [Called(each[0].source_id, first=each[0].title, now=each[-1].title) for each in named]
        new = revision_of(page, called, self._evidence.get(item_id))
        if new is not None:
            self._evidence.put(item_id, new)
        return new

    async def held_articles(self, *, since: datetime, after: ItemId | None, limit: int) -> Sequence[HeldArticle]:
        held = sorted(
            (
                (item_id, stamped)
                for item_id, stamped in self._evidence.items()
                if stamped.updated_at >= since and (after is None or item_id > after)
            ),
            key=lambda each: each[0],
        )
        return [
            HeldArticle(item=item, evidence=stamped.row, saved_at=stamped.updated_at)
            for item_id, stamped in held[:limit]
            if (item := self._items.get(item_id)) is not None
        ]


class MemoryScope:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._replies = InMemoryStoredReplies(transaction)
        self._reads = MemoryReads(transaction)
        self._items = MemoryItems(transaction)
        self._waiting = InMemoryWaitingWork(transaction, max_attempts=MAX_ATTEMPTS)
        self._outbox = InMemoryOutbox(transaction)

    @property
    def replies(self) -> StoredReplies:
        return self._replies

    @property
    def reads(self) -> MemoryReads:
        return self._reads

    @property
    def items(self) -> MemoryItems:
        return self._items

    @property
    def waiting(self) -> WaitingWork:
        return self._waiting

    @property
    def outbox(self) -> Outbox:
        return self._outbox


class FakeFetcher:
    """Answers each kind of request with what the test sets; keeps the requests it got."""

    def __init__(self) -> None:
        self.listing: Result[FetchResult, FetchError] = entries()
        self.page: Result[FetchResult, FetchError] = page("about it")
        self.down = False
        self.requests: list[FetchRequest] = []

    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        self.requests.append(request)
        await asyncio.sleep(0)  # an outside call lets other events in
        if self.down:
            raise Unavailable("fetcher")
        return self.listing if request.kind in {"listing", "feed"} else self.page


def entries(*links: str | None, title: str = "a title", dated: datetime | None = None) -> Ok[FetchResult]:
    excerpt = UntrustedText("a\x00 line")
    found = tuple(Entry(link=link, title=UntrustedText(title), excerpt=excerpt, published_at=dated) for link in links)
    return Ok(EntriesResult(kind="listing", final_url=REPOS.url, entries=found))


def page(
    text: str,
    *,
    title: str = "owner/a: A thing",
    readable: bool = True,
    image: str | None = None,
    refuses: tuple[PreviewRefusal, ...] = (),
) -> Ok[FetchResult]:
    return Ok(
        PageResult(
            kind="readme",
            final_url=Url(A),
            title=UntrustedText(title),
            text=UntrustedText(text),
            readable=readable,
            image=image,
            refuses=refuses,
        )
    )


A: Final = "https://github.com/owner/a"
B: Final = "https://github.com/owner/b"


class App:
    """Sourcing's three routes over one unit of work."""

    def __init__(self, units: UnitOfWork[SourcingScope], clock: ManualClock) -> None:
        self.units = units
        self.clock = clock
        self.fetcher = FakeFetcher()
        self.use(REPOS, OTHERS)

    def use(self, *sources: SourceConfig) -> None:
        """Start with this source list (again)."""
        listed, emitter = FileSourceList(sources), Emitter("sourcing", self.clock)
        self._intake = Intake[SourcingScope](
            service="sourcing",
            token=SecretStr(TOKEN),
            routes=[
                Route(Tick, TickHandler(listed, emitter, self.clock)),
                Route(ReadDue, ReadDueHandler(listed, self.fetcher, self.units, emitter, self.clock)),
                Route(FetchDue, FetchDueHandler(self.fetcher, emitter, self.clock)),
            ],
            unit_of_work=self.units,
            clock=self.clock,
        )

    async def post(self, payload: EventPayload) -> tuple[int, bytes]:
        headers = {
            "authorization": f"Bearer {TOKEN}",
            "x-hop-protocol": "v1",
            "ce_id": str(self.clock.new_id()),
            "ce_source": "sourcing",
            "ce_type": payload.event_type,
            "ce_subject": payload.subject(),
            "ce_time": self.clock.now().isoformat(),
        }
        return await self._intake.receive(headers, payload.model_dump_json().encode())

    async def deliver(self, payload: EventPayload) -> list[EventPayload]:
        """The payloads of the reply, decoded as their consumer decodes them."""
        status, body = await self.post(payload)
        assert status == 200, body
        return [
            payload_model(event["envelope"]["type"]).model_validate(event["envelope"]["data"])
            for event in json.loads(body)["emit"]
        ]

    async def fetched(self, fetch: EventPayload) -> list[EventPayload]:
        """The reply to ``fetch`` without its raw-layer records, after checking that each ``ItemEvidence`` comes with
        the ``ArticleRendered`` of the same item and revision, and nothing else does."""
        assert isinstance(fetch, FetchDue)
        reply = await self.deliver(fetch)
        evidence = [each for each in reply if not isinstance(each, ArticleRendered)]
        articles = [each for each in reply if isinstance(each, ArticleRendered)]
        assert [(each.item_id, each.seq, each.revision) for each in articles] == [
            (each.item_id, each.revision, each.revision) for each in evidence if isinstance(each, ItemEvidence)
        ]
        return evidence


BOTH_LOOKED: Final = 7_203
"""An advisory lock of the tests' own."""

ACTOR: Final = Actor("sourcing", EventCause(EventId(UUID("01890000-0000-7000-8000-000000000001"))))


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    with fresh_database() as url:
        await asyncio.to_thread(upgrade_to_head, url, MIGRATIONS)
        database = connect(url)
        yield database
        await database.dispose()


@pytest.fixture(params=["memory", "postgres"])
def app(request: pytest.FixtureRequest) -> App:
    clock = ManualClock(NOW)
    if request.param == "memory":
        return App(InMemoryUnitOfWork[SourcingScope](MemoryDatabase(clock), MemoryScope), clock)
    return on_postgres(request.getfixturevalue("database"), clock)


def on_postgres(database: Database, clock: ManualClock) -> App:
    scope = partial(SqlSourcingScope, waiting_max_attempts=MAX_ATTEMPTS)
    return App(SqlUnitOfWork[SourcingScope](database, scope), clock)


def read_at(hour: int, source: SourceConfig = REPOS) -> ReadDue:
    return ReadDue(read_id=ReadId(f"{source.id}@2026-01-02T{hour:02}:00Z"), source_id=source.id)


def kinds(payloads: list[EventPayload]) -> list[type[EventPayload]]:
    return [type(payload) for payload in payloads]


def only_fetch(payloads: list[EventPayload]) -> FetchDue:
    [fetch] = [payload for payload in payloads if isinstance(payload, FetchDue)]
    return fetch


def now_due(app: App, source: SourceConfig) -> ReadDue:
    return ReadDue(read_id=read_id_of(source.id, period_of(source, app.clock.now())), source_id=source.id)


async def test_a_tick_asks_for_each_read_its_sources_period_has_not_had(app: App) -> None:
    """Also when the period began before the source was listed."""
    app.use(REPOS)
    app.clock.advance(timedelta(minutes=20))
    tick = Tick(slot=SLOT + timedelta(minutes=20))
    assert await app.deliver(tick) == await app.deliver(tick) == [read_at(3)], "until the read is recorded"
    await app.deliver(read_at(3))
    app.use(REPOS, OTHERS)
    other = now_due(app, OTHERS)
    assert await app.deliver(tick) == [other], "a new one is read at once"
    app.fetcher.listing = Err(FetchTimeout())
    await app.deliver(other)
    assert await app.deliver(tick) == [], "a failed read is the period's one too"
    app.clock.advance(timedelta(minutes=40))
    assert await app.deliver(Tick(slot=SLOT + timedelta(hours=1))) == [read_at(4), now_due(app, OTHERS)]


async def test_a_backlog_of_ticks_asks_for_one_read_and_a_missed_one_skips_none(app: App) -> None:
    """The period is the clock's. What the ticks are for is hours ago."""
    app.use(REPOS)
    app.clock.advance(timedelta(hours=5, minutes=7))
    asked = [read for hour in range(5) for read in await app.deliver(Tick(slot=SLOT + timedelta(hours=hour)))]
    assert set(asked) == {read_at(8)}


async def test_a_read_gives_a_sighting_per_item_and_a_fetch_per_new_one(app: App) -> None:
    app.fetcher.listing = entries(A, None, f"{A}?utm_source=x", "https://github.com/owner", B)
    seen_a, seen_b, fetch_a, fetch_b = await app.deliver(read_at(3))
    assert app.fetcher.requests == [ListingRequest(url=REPOS.url, extractor="github-trending")]
    assert isinstance(seen_a, ItemSeen)
    assert isinstance(seen_b, ItemSeen)
    assert (seen_a.link, seen_a.publisher, seen_a.source_id) == (A, "github.com", "repos")
    assert (seen_a.read_id, seen_a.sighted_at, seen_b.link) == (read_at(3).read_id, NOW, B)
    assert (seen_a.title, seen_a.excerpt) == (UntrustedText("a title"), UntrustedText("a line"))
    assert fetch_a == FetchDue(item_id=seen_a.item_id, what=ReadmeTarget(repo=GitHubRepo(owner="owner", name="a")))
    assert fetch_b == FetchDue(item_id=seen_b.item_id, what=ReadmeTarget(repo=GitHubRepo(owner="owner", name="b")))


async def test_a_feed_is_read_as_one(app: App) -> None:
    app.use(FEED)
    app.fetcher.listing = entries("https://example.com/a")
    [_, fetch] = await app.deliver(read_at(3, FEED))
    assert app.fetcher.requests == [FeedRequest(url=FEED.url)]
    assert isinstance(fetch, FetchDue)
    assert fetch.what == ArticleTarget(url=Url("https://example.com/a"))


async def test_a_repository_says_one_thing_whichever_source_shows_it(app: App) -> None:
    """Read as an article for one source and as a README for another, the same page would be news at each change."""
    app.use(REPOS, FEED)
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.listing = entries(B)
    await app.deliver(read_at(4))
    app.fetcher.listing = entries(A)
    assert only_fetch(await app.deliver(read_at(5, FEED))) == fetch


async def test_the_address_a_read_was_redirected_to_is_no_items_link(app: App) -> None:
    app.use(FEED)
    private = Url("https://feeds.example.com/rss?token=a-token")
    listed = entries(private, "https://example.com/a").value
    assert isinstance(listed, EntriesResult)
    app.fetcher.listing = Ok(listed.model_copy(update={"final_url": private}))
    [seen, _] = await app.deliver(read_at(3, FEED))
    assert isinstance(seen, ItemSeen)
    assert seen.link == "https://example.com/a"


async def test_a_known_item_is_seen_again_and_not_fetched_again(app: App) -> None:
    app.fetcher.listing = entries(A)
    [first, _] = await app.deliver(read_at(3))
    [again] = await app.deliver(read_at(4))
    assert isinstance(first, ItemSeen)
    assert again == first.model_copy(update={"read_id": read_at(4).read_id})


async def test_a_doubled_tick_reads_once(app: App) -> None:
    app.fetcher.listing = entries(A, B)
    replies = await asyncio.gather(app.deliver(read_at(3)), app.deliver(read_at(3)))
    assert sorted(len(reply) for reply in replies) == [0, 4]
    fetched = len(app.fetcher.requests)
    assert await app.deliver(read_at(3)) == []
    assert len(app.fetcher.requests) == fetched


async def test_an_item_two_sources_show_at_once_is_fetched_once(app: App) -> None:
    app.fetcher.listing = entries(A)
    replies = await asyncio.gather(app.deliver(read_at(3)), app.deliver(read_at(3, OTHERS)))
    both = [payload for reply in replies for payload in reply]
    assert sorted(kind.__name__ for kind in kinds(both)) == ["FetchDue", "ItemSeen", "ItemSeen"]


async def test_a_sighting_another_event_stored_is_not_sent_again(app: App) -> None:
    """The natural key holds by itself, whatever the read's record says."""
    app.fetcher.listing = entries(A, B)
    [seen, *_] = await app.deliver(read_at(2))
    assert isinstance(seen, ItemSeen)
    assert seen.link == A
    early = seen.model_copy(update={"read_id": read_at(3).read_id})
    assert await app.units.run(ACTOR, lambda scope: scope.items.add_sighting(early)) == "again"
    [only] = await app.deliver(read_at(3))
    assert isinstance(only, ItemSeen)
    assert only.link == B


async def test_a_fetched_readme_becomes_evidence_and_a_changed_one_a_revision(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    [evidence] = await app.fetched(fetch)
    assert app.fetcher.requests[-1] == ReadmeRequest(repo=GitHubRepo(owner="owner", name="a"))
    assert evidence == ItemEvidence(
        item_id=fetch.item_id,
        revision=1,
        source_titles=(since(1, "a title"),),
        title=UntrustedText("owner/a: A thing"),
        title_since=1,
        text=UntrustedText("about it"),
        readable=True,
    )
    assert await app.fetched(fetch) == []
    app.fetcher.page = page("about it, rewritten")
    [changed] = await app.fetched(fetch)
    assert isinstance(changed, ItemEvidence)
    assert (changed.revision, changed.text.untrusted_str()) == (2, "about it, rewritten")


def since(revision: int, title: str, by: SourceConfig = REPOS) -> SourceTitle:
    return SourceTitle(source_id=by.id, title=UntrustedText(title), since=revision)


async def refetched(app: App, fetch: FetchDue, *pages: Ok[FetchResult]) -> list[ItemEvidence]:
    """What is told when the address answers each of ``pages`` in turn."""
    told: list[ItemEvidence] = []
    for answer in pages:
        app.fetcher.page = answer
        for evidence in await app.fetched(fetch):
            assert isinstance(evidence, ItemEvidence)
            told.append(evidence)
    return told


async def test_an_address_is_told_again_only_when_it_says_something_else(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    told = await refetched(
        app,
        fetch,
        page("", title="Sign in to read", readable=False),
        page("", title="Sign in to read, please", readable=False),
        page("", title="Tool 1.2.305", readable=False),
        page("the article"),
        page("", title="Sign in to read", readable=False),
        page("the article"),
        page("the article, with a new release"),
        page("the article, with a new release", title="Another title"),
        page("the article"),
    )
    assert [(each.revision, each.readable, each.text.untrusted_str()) for each in told] == [
        (1, False, ""),
        (2, True, "the article"),
        (3, True, "the article, with a new release"),
        (4, True, "the article, with a new release"),
        (5, True, "the article"),
    ]
    assert [each.title_since for each in told] == [1, 2, 2, 4, 5]
    assert {each.source_titles for each in told} == {(since(1, "a title"),)}


async def test_a_page_that_can_be_read_now_and_is_empty_is_told(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    told = await refetched(app, fetch, page("", readable=False), page(""), page(""), page("", readable=False))
    assert [(each.revision, each.readable, each.text) for each in told] == [
        (1, False, UntrustedText("")),
        (2, True, UntrustedText("")),
    ]


@pytest.mark.parametrize("readable", [True, False], ids=["read", "unread"])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Tool 1.2.304", "Tool 1.2.305"),
        ("Go 1.24", "Go 1.24.1"),
        ("Python 3.15.0rc2", "Python 3.15.0"),
        ("OpenSSL 1.1.1v", "OpenSSL 1.1.1w"),
        ("Firefox 145", "Firefox 146"),
        ("A thing", "The same thing"),
    ],
)
async def test_a_title_its_source_changed_is_told_whatever_the_page_says(
    app: App, before: str, after: str, readable: bool
) -> None:
    same = page("the same text" if readable else "", readable=readable)
    app.fetcher.listing = entries(A, title=before)
    fetch = only_fetch(await app.deliver(read_at(3)))
    (first,) = await refetched(app, fetch, same, same)
    await app.deliver(read_at(4))
    assert await refetched(app, fetch, same) == []

    app.fetcher.listing = entries(A, title=after)
    await app.deliver(read_at(5))
    (second,) = await refetched(app, fetch, same, same)
    assert (first.revision, first.source_titles) == (1, (since(1, before),))
    assert second == first.model_copy(update={"revision": 2, "source_titles": (since(2, after),)})


async def test_a_renamed_item_whose_page_cannot_be_read_any_more_keeps_its_text(app: App) -> None:
    app.fetcher.listing = entries(A, title="Tool 1.2.304")
    fetch = only_fetch(await app.deliver(read_at(3)))
    walled = page("", title="Sign in to read", readable=False)
    (first,) = await refetched(app, fetch, page("the article"), walled)
    app.fetcher.listing = entries(A, title="Tool 1.2.305")
    await app.deliver(read_at(4))
    (second,) = await refetched(app, fetch, walled, page("the article"))
    assert (second.revision, second.source_titles) == (2, (since(2, "Tool 1.2.305"),))
    assert (second.title, second.text, second.readable) == (first.title, first.text, True)


@pytest.mark.parametrize("readable", [True, False], ids=["read", "unread"])
async def test_two_sources_that_call_an_item_differently_do_not_make_it_new(app: App, readable: bool) -> None:
    same = page("the same text" if readable else "", readable=readable)
    titles = {REPOS.id: "Tool 1.2.304", OTHERS.id: "A new release of Tool 1.2.305"}

    async def read(hour: int, source: SourceConfig) -> list[EventPayload]:
        app.fetcher.listing = entries(A, title=titles[source.id])
        return await app.deliver(read_at(hour, source))

    fetch = only_fetch(await read(3, REPOS))
    assert len(await refetched(app, fetch, same)) == 1
    order = (OTHERS, REPOS, REPOS, OTHERS, OTHERS, REPOS, OTHERS)
    for hour, source in enumerate(order, start=4):
        await read(hour, source)
        assert await refetched(app, fetch, same) == []

    titles[OTHERS.id] = "A new release of Tool 1.2.306"
    await read(12, OTHERS)
    await read(13, REPOS)
    (renamed,) = await refetched(app, fetch, same, same)
    both = (since(2, titles[OTHERS.id], OTHERS), since(1, titles[REPOS.id]))
    assert (renamed.revision, renamed.source_titles) == (2, both)
    await read(14, REPOS)
    (changed,) = await refetched(app, fetch, page("another text"))
    assert (changed.revision, changed.source_titles) == (3, both)


async def listed(app: App, hour: int, source: SourceConfig, title: str) -> list[EventPayload]:
    """What is told when ``source`` shows A under ``title``, an hour's read a minute after the one before it."""
    app.clock.advance(timedelta(minutes=1))
    app.fetcher.listing = entries(A, title=title)
    return await app.deliver(read_at(hour, source))


async def test_every_sources_title_is_told_the_one_sighted_last_first(app: App) -> None:
    """Two renames between two fetches: neither hides the other, then or later."""
    fetch = only_fetch(await listed(app, 3, OTHERS, "A new tol"))
    await listed(app, 3, REPOS, "Tool 1.2.304")
    same = page("", title="", readable=False)
    (first,) = await refetched(app, fetch, same)
    assert first.source_titles == (since(1, "Tool 1.2.304"), since(1, "A new tol", OTHERS))

    await listed(app, 4, REPOS, "Tool 1.2.305")
    await listed(app, 4, OTHERS, "A new tool")
    (both,) = await refetched(app, fetch, same, same)
    assert both.source_titles == (since(2, "A new tool", OTHERS), since(2, "Tool 1.2.305"))

    await listed(app, 5, OTHERS, "A new tool!")
    (later,) = await refetched(app, fetch, same)
    assert later.source_titles == (since(3, "A new tool!", OTHERS), since(2, "Tool 1.2.305"))


async def test_a_source_that_gives_no_title_has_not_renamed_the_item(app: App) -> None:
    same = page("", title="", readable=False)
    fetch = only_fetch(await listed(app, 3, REPOS, " "))
    (unnamed,) = await refetched(app, fetch, same)
    assert unnamed.source_titles == (since(1, ""),)
    await listed(app, 4, REPOS, "Tool 1.2.304")
    (named,) = await refetched(app, fetch, same)
    assert named.source_titles == (since(2, "Tool 1.2.304"),)
    for hour, title in enumerate(("", "Tool 1.2.304", ""), start=5):
        await listed(app, hour, REPOS, title)
        assert await refetched(app, fetch, same) == []


async def test_a_read_applied_after_a_later_one_takes_no_title_back(app: App) -> None:
    same = page("the same text")
    fetch = only_fetch(await listed(app, 3, REPOS, "Tool 1.2.304"))
    await refetched(app, fetch, same)
    await listed(app, 5, REPOS, "Tool 1.2.305")
    (renamed,) = await refetched(app, fetch, same)
    assert renamed.source_titles == (since(2, "Tool 1.2.305"),)
    await listed(app, 4, REPOS, "Tool 1.2.304")
    assert await refetched(app, fetch, same) == []
    await listed(app, 6, REPOS, "Tool 1.2.305")
    assert await refetched(app, fetch, same) == []


async def test_evidence_is_cut_to_its_cap_and_holds_no_control_characters(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = page("a\x00b\x1b\n" + "é" * MAX_TEXT_BYTES)
    [evidence] = await app.fetched(fetch)
    assert isinstance(evidence, ItemEvidence)
    text = evidence.text.untrusted_str()
    assert text.startswith("ab\né")
    assert MAX_TEXT_BYTES - 1 <= len(text.encode()) <= MAX_TEXT_BYTES


def without_a_page(item_id: ItemId) -> ItemEvidence:
    return ItemEvidence(
        item_id=item_id,
        revision=1,
        source_titles=(since(1, "a title"),),
        title=UntrustedText(""),
        title_since=1,
        text=UntrustedText(""),
        readable=False,
    )


PICTURE: Final = "https://cdn.example.com/a.jpg"


async def test_evidence_carries_the_picture_and_what_its_page_refuses(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = page("about it", image=PICTURE, refuses=("summary", "picture"))
    [evidence] = await app.fetched(fetch)
    assert isinstance(evidence, ItemEvidence)
    assert (evidence.image, evidence.refuses) == (PICTURE, ("summary", "picture"))
    assert (evidence.title.untrusted_str(), evidence.text.untrusted_str()) == ("owner/a: A thing", "about it")


async def test_a_stored_picture_goes_with_the_next_revision_of_a_page_no_longer_read(app: App) -> None:
    app.fetcher.listing = entries(A, title="Tool 1.2.304")
    fetch = only_fetch(await app.deliver(read_at(3)))
    (first,) = await refetched(
        app,
        fetch,
        page("the article", image=PICTURE, refuses=("summary",)),
        page("the article", image="https://cdn.example.com/a-640.jpg"),
    )
    app.fetcher.listing = entries(A, title="Tool 1.2.305")
    await app.deliver(read_at(4))
    (second,) = await refetched(app, fetch, page("", title="Sign in to read", readable=False))
    assert second.revision == 2
    assert (second.image, second.refuses) == (first.image, first.refuses) == (PICTURE, ("summary",))


async def test_a_failed_fetch_is_told_and_waits_for_the_next_read_of_its_source(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = Err(HttpStatus(status=500))
    assert await app.fetched(fetch) == [without_a_page(fetch.item_id)]
    assert await app.fetched(fetch) == []

    app.fetcher.listing = entries(B)
    assert await app.deliver(read_at(3, OTHERS)) != [fetch]  # another source's read resumes nothing of this one's
    app.fetcher.listing = Err(FetchTimeout())  # nor need the read itself succeed, or still list the item
    assert await app.deliver(read_at(4)) == [fetch]

    app.fetcher.page = page("at last")
    [improved] = await app.fetched(fetch)
    assert isinstance(improved, ItemEvidence)
    assert (improved.revision, improved.readable, improved.text) == (2, True, UntrustedText("at last"))
    assert await app.deliver(read_at(5)) == []


async def test_a_fetch_that_keeps_failing_is_given_up_at_the_bound(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = Err(FetchTimeout())
    app.fetcher.listing = entries()
    assert kinds(await app.fetched(fetch)) == [ItemEvidence]
    for attempt in range(MAX_ATTEMPTS):
        assert await app.deliver(read_at(4 + attempt)) == [fetch]
        assert await app.fetched(fetch) == []
    assert await app.deliver(read_at(10)) == []


async def test_a_failed_read_is_said_and_recorded_and_the_next_one_goes_on(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    app.fetcher.listing = Err(FetchTimeout())
    with caplog.at_level(logging.WARNING, "sourcing"):
        assert await app.deliver(read_at(3)) == []
        assert await app.deliver(read_at(3)) == []
    assert [each.getMessage() for each in caplog.records] == ["a read of the source repos failed: timeout"]
    app.fetcher.listing = entries(A)
    assert await app.deliver(read_at(3)) == []
    assert kinds(await app.deliver(read_at(4))) == [ItemSeen, FetchDue]


async def test_a_fetcher_that_is_down_leaves_no_trace_and_the_event_comes_again(app: App) -> None:
    app.fetcher.listing = entries(A)
    app.fetcher.down = True
    assert (await app.post(read_at(3)))[0] == 503
    app.fetcher.down = False
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.down = True
    assert (await app.post(fetch))[0] == 503
    assert await app.units.run(ACTOR, lambda scope: scope.waiting.due(next_read_of(REPOS.id))) == []


async def test_an_answer_to_another_question_is_the_fetchers_failure(app: App) -> None:
    app.fetcher.listing = page("not a list")
    assert (await app.post(read_at(3)))[0] == 503
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = entries(A)
    assert (await app.post(fetch))[0] == 503


async def test_a_source_that_left_the_list_is_not_read(app: App) -> None:
    app.use(OTHERS)
    assert await app.deliver(read_at(3)) == []
    assert app.fetcher.requests == []


async def test_waiting_work_goes_to_the_source_that_shows_the_item_now(app: App) -> None:
    """Its own has left the list, and nothing else would ever resume it."""
    app.fetcher.listing = entries(A, B)
    _, _, fetch_a, fetch_b = await app.deliver(read_at(3))
    app.fetcher.page = Err(FetchTimeout())
    await app.fetched(fetch_a)
    await app.fetched(fetch_b)
    app.fetcher.listing = entries(A)
    assert kinds(await app.deliver(read_at(3, OTHERS))) == [ItemSeen], "the source is listed, so its item is its own"

    app.use(OTHERS)
    assert (await app.deliver(read_at(4, OTHERS)))[1:] == [fetch_a]
    await app.fetched(fetch_a)
    app.fetcher.listing = entries()
    assert await app.deliver(read_at(5, OTHERS)) == [fetch_a], "from now on it waits for this source"
    app.fetcher.page = page("at last")
    assert kinds(await app.fetched(fetch_a)) == [ItemEvidence]
    assert await app.deliver(read_at(6, OTHERS)) == []


async def test_an_item_taken_over_with_nothing_waiting_is_not_fetched(app: App) -> None:
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    await app.fetched(fetch)
    app.use(OTHERS)
    assert kinds(await app.deliver(read_at(4, OTHERS))) == [ItemSeen]
    assert await app.deliver(read_at(5, OTHERS)) != [fetch]


async def test_an_entry_too_old_for_one_source_is_a_story_when_another_shows_it(app: App) -> None:
    app.fetcher.listing = entries(A, dated=NOW - timedelta(days=8))
    assert await app.deliver(read_at(3)) == []
    app.fetcher.listing = entries(A)
    assert kinds(await app.deliver(read_at(3, OTHERS))) == [ItemSeen, FetchDue]


async def add(app: App, hour: int, *links: str, source: SourceConfig = REPOS, title: str = "a title") -> bool:
    """One read of ``source``; whether it asks for a fetch of A."""
    app.fetcher.listing = entries(*links, title=title)
    told = await app.deliver(read_at(hour, source))
    links_of = {each.item_id: each.link for each in told if isinstance(each, ItemSeen)}
    return any(isinstance(each, FetchDue) and links_of[each.item_id] == A for each in told)


async def test_an_item_that_was_gone_and_is_back_is_fetched_again(app: App) -> None:
    assert await add(app, 3, A)
    assert not await add(app, 4, A, B)
    assert not await add(app, 5, B)
    assert await add(app, 6, A)
    assert not await add(app, 7, A)


async def test_a_failed_read_in_between_does_not_make_an_item_absent(app: App) -> None:
    assert await add(app, 3, A)
    app.fetcher.listing = Err(FetchTimeout())
    await app.deliver(read_at(4))
    assert not await add(app, 5, A)


async def test_an_item_another_source_still_shows_is_not_gone(app: App) -> None:
    assert await add(app, 3, A)
    assert not await add(app, 3, A, source=OTHERS)
    assert not await add(app, 4, B)
    assert not await add(app, 5, A), "the other one's last good read held it"
    assert not await add(app, 6, B)
    assert not await add(app, 6, B, source=OTHERS)
    assert await add(app, 7, A, source=OTHERS)


async def test_a_read_answered_late_does_not_make_an_item_absent(app: App) -> None:
    """What is last goes by the time a read is for."""
    assert await add(app, 3, A)
    assert not await add(app, 5, A)
    assert not await add(app, 4, B)
    assert not await add(app, 6, A)


async def test_an_item_its_source_renamed_is_fetched_again(app: App) -> None:
    old, new = "Tool 1.2.304", "Tool 1.2.305"
    assert await add(app, 3, A, title=old)
    assert not await add(app, 3, A, source=OTHERS, title=new), "two sources' titles are not compared"
    assert await add(app, 4, A, title=new)
    assert not await add(app, 5, A, title="")
    assert not await add(app, 6, A, title=new), "a read that gave none does not count"
    assert not await add(app, 8, A, title=new)
    assert not await add(app, 7, A, title=new)


async def test_a_title_answered_late_renames_nothing_after_it(app: App) -> None:
    assert await add(app, 3, A, title="Tool 1.2.304")
    assert await add(app, 5, A, title="Tool 1.2.305")
    assert not await add(app, 4, A, title="Tool 1.2.304")
    assert not await add(app, 6, A, title="Tool 1.2.305")


async def test_an_item_back_with_its_fetch_still_waiting_is_fetched_once(app: App) -> None:
    app.fetcher.listing = entries(A, title="Tool 1.2.304")
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = Err(FetchTimeout())
    await app.fetched(fetch)
    app.fetcher.listing = entries(A, title="Tool 1.2.305")
    assert only_fetch(await app.deliver(read_at(4))) == fetch
    [told] = await app.fetched(fetch)
    assert isinstance(told, ItemEvidence)
    assert (told.revision, told.source_titles) == (2, (since(2, "Tool 1.2.305"),)), "told, read or not"


async def test_reads_and_refused_entries_are_counted_by_source(database: Database) -> None:
    def figure(name: str, **labels: str) -> float:
        return REGISTRY.get_sample_value(name, {"source": "counted"} | labels) or 0

    counted = REPOS.model_copy(update={"id": SourceId("counted")})
    app = on_postgres(database, ManualClock(NOW))
    app.use(counted)
    app.fetcher.listing = entries(A, None, None, "https://github.com/owner")
    await app.deliver(read_at(3, counted))
    await app.deliver(read_at(3, counted))
    app.fetcher.listing = Err(FetchTimeout())
    await app.deliver(read_at(4, counted))

    async def undone(scope: SourcingScope) -> None:
        await scope.reads.record(read_at(5, counted).read_id, counted.id, ReadSucceeded(1, {"no-link": 1}))
        raise RuntimeError("undone")

    with pytest.raises(RuntimeError, match="undone"):
        await app.units.run(ACTOR, undone)
    assert [figure("sourcing_reads_total", outcome=each) for each in ("ok", "timeout")] == [1, 1]
    refused = [figure("sourcing_entries_refused_total", reason=each) for each in ("no-link", "not-a-repo")]
    assert refused == [2, 1]


async def test_evidence_of_an_item_not_held_is_dropped(app: App) -> None:
    unknown = FetchDue(item_id=ItemId("0" * 64), what=ReadmeTarget(repo=GitHubRepo(owner="owner", name="a")))
    assert await app.deliver(unknown) == []
    app.fetcher.page = Err(FetchTimeout())
    assert await app.deliver(unknown) == []


async def test_the_records_behind_a_read(database: Database) -> None:
    app = on_postgres(database, ManualClock(NOW))
    app.fetcher.listing = entries(A, None, None, "http://github.com/owner/b")
    await app.deliver(read_at(3))
    app.fetcher.listing = Err(FetchTimeout())
    await app.deliver(read_at(4))
    async with database.sessions() as session:
        good, failed = (await session.scalars(select(ReadRow).order_by(ReadRow.read_id))).all()
        sighting = (await session.scalars(select(SightingRow))).one()
    assert (good.source_id, good.outcome, good.accepted) == ("repos", "ok", 1)
    assert good.refused == {"no-link": 2, "link-refused": 1}
    assert (failed.outcome, failed.accepted, failed.refused) == ("timeout", 0, {})
    assert (sighting.read_id, sighting.sighted_at, sighting.published_at) == (good.read_id, NOW, None)
    assert (sighting.title, sighting.excerpt) == ("a title", "a line")
    assert good.created_by.startswith("sourcing/event:")
    assert sighting.created_by == good.created_by != failed.created_by


async def test_a_stored_picture_that_no_longer_passes_its_check_is_read_back_as_none(database: Database) -> None:
    app = on_postgres(database, ManualClock(NOW))
    app.fetcher.listing = entries(A, title="Tool 1.2.304")
    fetch = only_fetch(await app.deliver(read_at(3)))
    await refetched(app, fetch, page("the article", image=PICTURE))
    async with database.engine.begin() as connection:
        await connection.execute(update(EvidenceRow).values(image="http://cdn.example.com/no-longer-allowed.jpg"))
    app.fetcher.listing = entries(A, title="Tool 1.2.305")
    await app.deliver(read_at(4))
    (renamed,) = await refetched(app, fetch, page("", readable=False))
    assert (renamed.revision, renamed.image, renamed.text.untrusted_str()) == (2, None, "the article")


async def test_an_item_whose_stored_link_is_refused_stops_nothing(database: Database) -> None:
    """A release made ``check_link`` stricter: the item's own work is given up, and its source reads on."""
    app = on_postgres(database, ManualClock(NOW))
    app.fetcher.listing = entries(A)
    fetch = only_fetch(await app.deliver(read_at(3)))
    app.fetcher.page = Err(FetchTimeout())
    await app.fetched(fetch)
    async with database.engine.begin() as connection:
        await connection.execute(update(ItemRow).values(link="http://example.com/no-longer-allowed"))

    app.fetcher.listing = entries(B)
    assert kinds(await app.deliver(read_at(4))) == [ItemSeen, FetchDue]
    assert await app.fetched(fetch) == []
    for hour in range(5, 5 + MAX_ATTEMPTS):
        assert kinds(await app.deliver(read_at(hour))) == [ItemSeen]
    assert await app.units.run(ACTOR, lambda scope: scope.waiting.park(fetch.item_id, "x", next_read_of(REPOS.id))) == (
        "lost"
    ), "given up and counted, not forgotten"


async def test_two_reads_that_insert_one_new_item_at_once_both_go_through(database: Database) -> None:
    """Two unique keys name an item. An insert first looks for a held row and then writes its index entries, and two
    that both looked in time meet at each key in turn. Here both are held between the two steps: by an index of the
    test's own, made before the keys' and so written first, whose expression waits for a lock."""
    async with database.engine.begin() as connection:
        for statement in (
            "ALTER TABLE items DROP CONSTRAINT items_pkey CASCADE, DROP CONSTRAINT items_link_key",
            f"""CREATE FUNCTION held(text) RETURNS text IMMUTABLE LANGUAGE plpgsql
                AS 'BEGIN PERFORM pg_advisory_xact_lock_shared({BOTH_LOOKED}); RETURN $1; END'""",
            "CREATE INDEX ON items (held(item_id))",
            "ALTER TABLE items ADD PRIMARY KEY (item_id), ADD UNIQUE (link)",
        ):
            await connection.execute(sql(statement))
    app = on_postgres(database, ManualClock(NOW))
    app.fetcher.listing = entries(A)
    async with database.engine.begin() as holding:
        await holding.execute(sql(f"SELECT pg_advisory_xact_lock({BOTH_LOOKED})"))
        reads = [asyncio.create_task(app.deliver(read_at(3, source))) for source in (REPOS, OTHERS)]
        waiting = sql("SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'advisory' AND objid = :lock")
        while await holding.scalar(waiting, {"lock": BOTH_LOOKED}) != len(reads):  # noqa: ASYNC110 - no event for it
            await asyncio.sleep(0.01)
    told = kinds([each for read in reads for each in await read])
    assert (told.count(ItemSeen), told.count(FetchDue)) == (2, 1)


async def test_two_reads_with_the_same_news_in_another_order_both_go_through(database: Database) -> None:
    """Each is held after its first new item until the other has one too, or waits for that very item. Were they to take
    them as their pages list them, each would hold what the other needs next."""
    async with database.engine.begin() as connection:
        for statement in (
            f"""CREATE FUNCTION held() RETURNS trigger LANGUAGE plpgsql
                AS 'BEGIN PERFORM pg_advisory_xact_lock_shared({BOTH_LOOKED}); RETURN NULL; END'""",
            "CREATE TRIGGER held AFTER INSERT ON items FOR EACH ROW EXECUTE FUNCTION held()",
        ):
            await connection.execute(sql(statement))
    waiting = sql("SELECT count(*) FROM pg_locks WHERE NOT granted")
    app = on_postgres(database, ManualClock(NOW))
    async with database.engine.begin() as holding:
        await holding.execute(sql(f"SELECT pg_advisory_xact_lock({BOTH_LOOKED})"))
        reads = []
        for source, links in ((REPOS, (A, B)), (OTHERS, (B, A))):
            app.fetcher.listing = entries(*links)
            reads.append(asyncio.create_task(app.deliver(read_at(3, source))))
            while await holding.scalar(waiting) != len(reads):  # noqa: ASYNC110 - no event for it
                await asyncio.sleep(0.01)
    told = [await read for read in reads]
    assert [[each.link for each in payloads if isinstance(each, ItemSeen)] for payloads in told] == [[A, B], [B, A]]
    assert sum(isinstance(each, FetchDue) for payloads in told for each in payloads) == 2


async def test_a_republish_goes_out_with_the_next_ticks_once_in_item_order(app: App) -> None:
    """RS5b: the raw layer again from Sourcing's records, through the outbox; nothing is emitted by the command."""
    app.fetcher.listing = entries(A, B)
    fetches = [each for each in await app.deliver(read_at(3)) if isinstance(each, FetchDue)]
    app.fetcher.page = page("the article")
    sent = [each for fetch in fetches for each in await app.deliver(fetch) if isinstance(each, ArticleRendered)]

    republished = await republish_articles(app.units, Emitter("sourcing", app.clock), since=NOW - timedelta(days=1))

    app.use()  # no source is due: what the tick sends is the outbox alone
    tick = Tick(slot=SLOT + timedelta(minutes=1))
    replayed = await app.deliver(tick)
    assert republished == len(replayed) == 2

    def said(article: EventPayload) -> tuple[object, ...]:
        """What a replay keeps: the page's own facts of that reading (where it ended, its language) are not stored."""
        assert isinstance(article, ArticleRendered)
        return (article.item_id, article.seq, article.revision, article.title, article.body, article.rules)

    assert [said(each) for each in replayed] == [said(each) for each in sorted(sent, key=lambda each: each.item_id)]
    assert await app.deliver(Tick(slot=SLOT + timedelta(minutes=2))) == [], "each goes out once"


async def test_a_tick_sends_the_outbox_after_its_reads_and_at_most_a_batch(app: App) -> None:
    emitter = Emitter("sourcing", app.clock)
    owed = [emitter.emit_for_command(Tick(slot=SLOT + timedelta(minutes=n))) for n in range(OUTBOX_BATCH + 1)]
    await app.units.run(ACTOR, lambda scope: scope.outbox.put(owed))
    app.use(REPOS)
    app.clock.advance(timedelta(minutes=20))
    first = await app.deliver(Tick(slot=SLOT + timedelta(minutes=20)))
    assert first[0] == read_at(3)
    assert first[1:] == [each.envelope.data for each in owed[:OUTBOX_BATCH]]
    assert await app.deliver(read_at(3)) is not None
    assert await app.deliver(Tick(slot=SLOT + timedelta(minutes=21))) == [owed[-1].envelope.data]
