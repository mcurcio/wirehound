"""The view and the feed query over in-memory repositories and over Postgres as the service's own revisions make it;
then the route, and the composed app over HTTP."""

import re
import shutil
from base64 import b64encode
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Any, Final, cast
from uuid import UUID

import httpx
import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from psycopg.types.json import Jsonb
from pydantic import SecretStr
from sqlalchemy import create_engine, select, update

import consumer_api
from checked_line.line import check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from consumer_api.adapters import routes
from consumer_api.adapters.consumers import ConfiguredConsumers, ConsumerCredential
from consumer_api.adapters.repositories import SqlConsumerApiScope
from consumer_api.adapters.tables import ConsumerApiBase, ViewStoryRow
from consumer_api.app.feed import FeedDocument, FeedQuery, NotModified
from consumer_api.app.handlers import StoryChangedHandler, StoryGoneHandler, StoryJudgedHandler
from consumer_api.app.stories import StoriesQuery, cursor_of, place_of, since
from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import FoldedIn, ViewStory, in_feed, kept, viewed
from consumer_api.main import ConsumerApiSettings, create_app
from consumer_api.ports import ConsumerApiScope, FeedPage, Told
from contracts.ids import ConsumerName, EventId, Host, ItemId, SourceId, StoryId
from contracts.internal.events import Member, StoryChanged, StoryGone, StoryJudged
from contracts.protocol import Envelope
from contracts.published import CitedLine, KeyPoint, Lead, StoriesPage, Summary, Verdict
from events.handler import Applied
from persistence.ports import Actor, EventCause, StoredReplies, UnitOfWork, UpsertResult
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.memory import (
    InMemoryStoredReplies,
    InMemoryUnitOfWork,
    ManualClock,
    MemoryDatabase,
    MemoryTransaction,
    Table,
)
from persistence.testing.postgres import fresh_database
from primitives.result import Ok

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
MIGRATIONS = Path(consumer_api.__file__).parent / "migrations"
EVENT = EventId(UUID("01890000-0000-7000-8000-00000000ffff"))
ACTOR = Actor("consumer-api", EventCause(EVENT))
READER = Consumer(ConsumerName("a-reader"), "feed")

VIEW: Final = Table[StoryId, ViewStory]("view_stories")
GONE: Final = Table[StoryId, int]("gone_stories")
VERDICTS: Final = Table[StoryId, StoryJudged]("story_verdicts")


class MemoryView:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._stories = transaction.rows(VIEW)
        self._gone = transaction.rows(GONE)
        self._verdicts = transaction.rows(VERDICTS)

    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        """``upsert_if_newer``, by the revision as the table orders by it; a story gone at that revision is stale."""
        held = self._stories.get(story.story_id)
        gone = self._gone.get(story.story_id)
        if (held is not None and held.revision >= story.revision) or (gone is not None and gone >= story.revision):
            return "stale"
        self._stories.put(story.story_id, viewed(story))
        return "applied"

    async def apply_gone(self, gone: StoryGone) -> UpsertResult:
        held = self._gone.get(gone.story_id)
        if held is not None and held >= gone.revision:
            return "stale"
        self._gone.put(gone.story_id, gone.revision)
        story = self._stories.get(gone.story_id)
        if story is not None and story.revision < gone.revision:
            self._stories.delete(gone.story_id)
        return "applied"

    async def apply_verdict(self, judged: StoryJudged) -> UpsertResult:
        held = self._verdicts.get(judged.story_id)
        if held is not None and held.seq >= judged.seq:
            return "stale"
        self._verdicts.put(judged.story_id, judged)
        return "applied"

    def _judged(self, story: ViewStory) -> ViewStory:
        judged = self._verdicts.get(story.story_id)
        if judged is None or judged.outcome == "gone" or judged.reason is None:
            return story
        verdict = Verdict(
            outcome=judged.outcome,
            story_version=judged.story_version,
            profile_version=judged.profile_version,
            score=judged.score,
            matched=judged.matched,
            reason=judged.reason,
            judged_at=judged.judged_at,
        )
        return replace(story, verdict=verdict)

    async def told_after(self, after: Told, limit: int, *, kept_only: bool = False) -> tuple[ViewStory, ...]:
        rows = [self._judged(each.row) for _, each in self._stories.items()]
        later = sorted(
            (
                row
                for row in rows
                if Told(row.told_at, row.story_id) > after and in_feed(row) and (kept(row) or not kept_only)
            ),
            key=_place,
        )
        return tuple(later[:limit])

    async def story(self, story_id: StoryId) -> ViewStory | None:
        held = self._stories.get(story_id)
        story = None if held is None else self._judged(held)
        return story if story is not None and in_feed(story) else None

    async def feed(self, limit: int, *, kept_only: bool = False) -> FeedPage:
        rows = {story_id: self._judged(each.row) for story_id, each in self._stories.items()}
        held = [
            replace(row, earlier=rows[row.follows].headline) if row.follows in rows else row
            for row in rows.values()
            if in_feed(row) and (kept(row) or not kept_only)
        ]
        return FeedPage.of(sorted(held, key=lambda each: (each.first_seen, each.story_id), reverse=True)[:limit])


def _place(story: ViewStory) -> Told:
    return Told(story.told_at, story.story_id)


@dataclass(frozen=True, slots=True)
class MemoryScope:
    replies: StoredReplies
    view: MemoryView


def memory_scope(transaction: MemoryTransaction) -> ConsumerApiScope:
    return MemoryScope(InMemoryStoredReplies(transaction), MemoryView(transaction))


@asynccontextmanager
async def in_memory() -> AsyncIterator[UnitOfWork[ConsumerApiScope]]:
    yield InMemoryUnitOfWork(MemoryDatabase(ManualClock(NOW)), memory_scope)


@asynccontextmanager
async def on_postgres() -> AsyncIterator[UnitOfWork[ConsumerApiScope]]:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        yield SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope)
        await database.dispose()


@pytest.fixture(params=[in_memory, on_postgres], ids=["memory", "postgres"])
async def units(request: pytest.FixtureRequest) -> AsyncIterator[UnitOfWork[ConsumerApiScope]]:
    param: Any = request.param
    async with param() as made:
        yield made


class Titles:
    """A renderer that only lists what it was given."""

    def __init__(self, fingerprint: str = "titles") -> None:
        self.fingerprint = fingerprint

    def render(self, stories: Sequence[ViewStory]) -> bytes:
        return "\n".join(story.headline for story in stories).encode()


def changed(number: int, headline: str = "A headline", *, version: int = 1, hours: int = 0) -> StoryChanged:
    link, checked = check_link(f"https://example.com/{number}"), check_line(UntrustedText(headline))
    assert isinstance(link, Ok)
    assert isinstance(checked, Ok)
    item, publisher = ItemId(f"{number:064x}"), Host("example.com")
    return StoryChanged(
        story_id=StoryId(UUID(f"01890000-0000-7000-8000-{number:012}")),
        version=version,
        revision=version,
        told_at=NOW + timedelta(hours=hours),
        headline=checked.value,
        lead=Lead(url=link.value, publisher=publisher, readable=False),
        lead_item_id=item,
        members=(
            Member(
                item_id=item,
                revision=1,
                readable=True,
                source_id=SourceId("a-source"),
                publisher=publisher,
                link=link.value,
            ),
        ),
        member_count=1,
        first_seen=NOW + timedelta(hours=hours),
        last_seen=NOW + timedelta(days=number),
    )


async def handle(
    units: UnitOfWork[ConsumerApiScope], *stories: StoryChanged | StoryGone | StoryJudged, at: datetime = NOW
) -> None:
    for story in stories:
        await units.run(ACTOR, partial(_applied, story=story, at=at))


async def _applied(scope: ConsumerApiScope, *, story: StoryChanged | StoryGone | StoryJudged, at: datetime) -> None:
    if isinstance(story, StoryJudged):
        judged = Envelope[StoryJudged](
            id=EVENT, source="interest-desk", type=story.event_type, subject=story.subject(), time=at, data=story
        )
        assert await StoryJudgedHandler().apply(judged, None, scope) == Applied(emit=())
    elif isinstance(story, StoryGone):
        gone = Envelope[StoryGone](
            id=EVENT, source="story-desk", type=story.event_type, subject=story.subject(), time=at, data=story
        )
        assert await StoryGoneHandler().apply(gone, None, scope) == Applied(emit=())
    else:
        told = Envelope[StoryChanged](
            id=EVENT, source="story-desk", type=story.event_type, subject=story.subject(), time=at, data=story
        )
        assert await StoryChangedHandler().apply(told, None, scope) == Applied(emit=())


def _member(number: int, link: str, publisher: Host) -> Member:
    checked = check_link(link)
    assert isinstance(checked, Ok)
    return Member(
        item_id=ItemId(f"{number:064x}"),
        revision=1,
        readable=True,
        source_id=SourceId("a-source"),
        publisher=publisher,
        link=checked.value,
    )


async def page(units: UnitOfWork[ConsumerApiScope], limit: int = 200) -> FeedPage:
    return await units.run(ACTOR, lambda scope: scope.view.feed(limit))


async def test_the_view_keeps_the_newest_version_of_each_story(units: UnitOfWork[ConsumerApiScope]) -> None:
    newest = changed(1, "Second", version=2, hours=1)
    await handle(units, changed(1, "First"), newest, changed(1, "First"), changed(2, "Other"))
    assert (await page(units)).stories == (viewed(newest), viewed(changed(2, "Other")))


async def test_a_quiet_record_of_a_told_version_is_kept_and_changes_the_validator(
    units: UnitOfWork[ConsumerApiScope],
) -> None:
    """A member that joins quietly is a new revision of the same told version: kept, whatever order the two come in."""
    told = changed(1, "Told")
    quiet = told.model_copy(update={"revision": 2, "member_count": 2})
    await handle(units, told)
    before = await page(units)
    await handle(units, quiet, told, at=NOW + timedelta(hours=3))
    after = await page(units)
    assert [(each.revision, each.headline, each.told_at) for each in after.stories] == [(2, "Told", told.told_at)]
    assert after.etag != before.etag


async def test_a_story_gone_leaves_the_feed_and_an_older_record_does_not_bring_it_back(
    units: UnitOfWork[ConsumerApiScope],
) -> None:
    merged, survivor = changed(1, "Merged", version=2), changed(2, "Survivor")
    gone = StoryGone(story_id=merged.story_id, revision=3, into=survivor.story_id)
    await handle(units, merged, survivor, gone, changed(1, "Merged", version=1), merged)
    assert [story.headline for story in (await page(units)).stories] == ["Survivor"]


async def test_a_story_gone_before_its_record_arrives_stays_gone(units: UnitOfWork[ConsumerApiScope]) -> None:
    """Records of one story can arrive in any order: the gone one first, then the last told."""
    story = changed(1, version=2)
    await handle(units, StoryGone(story_id=story.story_id, revision=3), story)
    assert (await page(units)).stories == ()


async def test_a_record_after_the_story_went_is_kept(units: UnitOfWork[ConsumerApiScope]) -> None:
    """The highest revision wins, whichever kind it is: Story desk wrote the story again after it went."""
    story = changed(1, version=2)
    again = changed(1, "Back", version=4)
    await handle(units, story, StoryGone(story_id=story.story_id, revision=3), again)
    assert [each.headline for each in (await page(units)).stories] == ["Back"]


async def test_an_entry_shows_the_headline_its_earlier_story_has_now(units: UnitOfWork[ConsumerApiScope]) -> None:
    """Whichever of the two arrives first, and the page is another one when only that headline changes."""
    follower = changed(2, "What is new", hours=1).model_copy(update={"follows": changed(1).story_id})
    await handle(units, follower)
    assert [story.earlier for story in (await page(units)).stories] == [None]
    await handle(units, changed(1, "First told"))
    before = await page(units)
    assert [(story.headline, story.earlier) for story in before.stories] == [
        ("What is new", "First told"),
        ("First told", None),
    ]
    await handle(units, changed(1, "Told better", version=2))
    (shown, _) = (after := await page(units)).stories
    assert (shown.revision, shown.earlier) == (1, "Told better")
    assert after.etag != before.etag


async def test_a_storys_other_reports_and_when_it_was_told_are_kept(units: UnitOfWork[ConsumerApiScope]) -> None:
    """Each other report by its publisher, in member order; the lead's own link is not among them, also when another
    item is at it."""
    story, joined = changed(1), changed(2).members[0]
    elsewhere = _member(3, "https://www.example.org/3", Host("example.org"))
    at_the_lead = _member(4, story.lead.url, story.lead.publisher)
    said = Summary(opening=(CitedLine(line=story.headline),), key_points=(KeyPoint(id="k1", line=story.headline),))
    members = (*story.members, joined, at_the_lead, elsewhere)
    later = NOW + timedelta(hours=5)
    grown = story.model_copy(
        update={
            "version": 2,
            "revision": 2,
            "told_at": later,
            "members": members,
            "member_count": len(members),
            "summary": said,
        }
    )
    await handle(units, story)
    await handle(units, grown, at=later + timedelta(minutes=1))
    (shown,) = (await page(units)).stories
    reports = (FoldedIn(joined.link, Host("example.com")), FoldedIn(elsewhere.link, Host("example.org")))
    assert (shown.folded_in, shown.summary, shown.told_at) == (reports, said, later), "told_at, not the event's time"
    assert shown.first_seen == story.first_seen


async def test_the_feed_is_newest_first_up_to_its_limit(units: UnitOfWork[ConsumerApiScope]) -> None:
    await handle(units, changed(1, hours=1), changed(2, hours=3), changed(3, hours=2), changed(4, hours=2))
    everything = await page(units)
    assert [story.story_id.int & 0xF for story in everything.stories] == [2, 4, 3, 1]
    first = await page(units, limit=2)
    assert first.stories == everything.stories[:2]
    assert first == FeedPage.of(everything.stories[:2])


async def test_the_query_answers_a_document_then_not_modified(units: UnitOfWork[ConsumerApiScope]) -> None:
    query = FeedQuery(units, Titles())
    await handle(units, changed(1, "First"))
    document = await query.feed(READER, None)
    assert isinstance(document, FeedDocument)
    assert document.body == b"First"

    etag = document.etag
    for same in (etag, f"W/{etag}", f'"other", {etag}', f'W/"x",W/{etag}', "*", " * "):
        assert await query.feed(READER, same) == NotModified(etag), same
    for other in ('"other"', "", etag.strip('"'), f'"x{etag[1:]}'):
        assert await query.feed(READER, other) == document, other

    rewritten = await FeedQuery(units, Titles("written otherwise")).feed(READER, etag)
    assert isinstance(rewritten, FeedDocument), "the same stories in another document"

    await handle(units, changed(1, "First", version=2, hours=1))
    moved = await query.feed(READER, etag)
    assert isinstance(moved, FeedDocument)
    assert moved.etag != etag


@pytest.mark.parametrize("scope", ["deliver", "answer"])
async def test_the_feed_needs_its_scope(scope: Any) -> None:
    async with in_memory() as units:
        with pytest.raises(PermissionError):
            await FeedQuery(units, Titles()).feed(Consumer(ConsumerName("an-agent"), scope), None)


async def test_a_stored_headline_that_fails_its_check_is_left_out(caplog: pytest.LogCaptureFixture) -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        units = SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope)
        kept = changed(1, "Kept").model_copy(update={"follows": changed(2).story_id})
        await handle(units, kept, changed(2))
        async with database.engine.begin() as connection:
            bad = update(ViewStoryRow).where(ViewStoryRow.story_id == changed(2).story_id)
            await connection.execute(bad.values(headline="<b>not checked</b>"))
        assert [(story.headline, story.earlier) for story in (await page(units)).stories] == [("Kept", None)]
        async with database.sessions() as session:
            authors = (await session.scalars(select(ViewStoryRow.created_by).distinct())).all()
        await database.dispose()
    assert authors == [ACTOR.label()]
    assert str(changed(2).story_id) in caplog.text
    assert "not checked" not in caplog.text


def test_the_revisions_make_the_mapped_tables() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), ConsumerApiBase.metadata) == []
        engine.dispose()


async def test_stories_held_before_an_entry_said_more_stay_in_the_feed(tmp_path: Path) -> None:
    first = tmp_path / "migrations"
    shutil.copytree(
        MIGRATIONS, first, ignore=shutil.ignore_patterns("0002*", "0003*", "0004*", "0005*", "0006*", "0007*", "0008*")
    )
    held = changed(1, "Told before")
    with fresh_database() as url:
        upgrade_to_head(url, first)
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            connection.execute(
                "INSERT INTO view_stories (story_id, version, headline, lead, first_seen, created_at, created_by,"
                " updated_at, updated_by) VALUES (%s, 1, %s, %s, %s, now(), 'a test', now(), 'a test')",
                (held.story_id, held.headline, held.lead.model_dump_json(), held.first_seen),
            )
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        shown = await page(SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope))
        await database.dispose()
    assert shown.stories == (viewed(held),)


async def test_what_a_story_said_before_is_read_in_the_new_shape(tmp_path: Path) -> None:
    """Revision 0003: three lines become the opening, none no summary (never an empty one, which could not be read
    back)."""
    before = tmp_path / "migrations"
    later = ("0003*", "0004*", "0005*", "0006*", "0007*", "0008*")
    shutil.copytree(MIGRATIONS, before, ignore=shutil.ignore_patterns(*later))
    said, silent = changed(1, "Said before"), changed(2, "Silent before")
    lines = ("What happened", "To whom", "When")
    with fresh_database() as url:
        upgrade_to_head(url, before)
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            for story, summary in ((said, list(lines)), (silent, [])):
                connection.execute(
                    "INSERT INTO view_stories (story_id, version, headline, lead, first_seen, follows, summary,"
                    " folded_in, changed_at, created_at, created_by, updated_at, updated_by)"
                    " VALUES (%s, 1, %s, %s, %s, NULL, %s, '[]', %s, now(), 'a test', now(), 'a test')",
                    (
                        story.story_id,
                        story.headline,
                        story.lead.model_dump_json(),
                        story.first_seen,
                        Jsonb(summary),
                        story.first_seen,
                    ),
                )
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        shown = await page(SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope))
        await database.dispose()
    told = {story.headline: story.summary for story in shown.stories}
    opening = tuple(line for each in lines if isinstance(line := check_line(UntrustedText(each)), Ok))
    held_before = Summary(opening=tuple(CitedLine(line=each.value) for each in opening))
    assert told == {"Said before": held_before, "Silent before": None}


async def test_other_reports_stored_as_links_are_read_with_their_publishers(tmp_path: Path) -> None:
    """Revision 0004: each link becomes a report by its host, lower-case, without ``www.``; none stays none."""
    before = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, before, ignore=shutil.ignore_patterns("0004*", "0005*", "0006*", "0007*", "0008*"))
    reported, alone = changed(1, "Reported widely"), changed(2, "Reported once")
    others = ("https://www.example.org/b?x=1", "https://news.example.net/c", "https://wwwexample.com/d")
    with fresh_database() as url:
        upgrade_to_head(url, before)
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            for story, links in ((reported, list(others)), (alone, [])):
                connection.execute(
                    "INSERT INTO view_stories (story_id, version, headline, lead, first_seen, follows, summary,"
                    " folded_in, changed_at, created_at, created_by, updated_at, updated_by)"
                    " VALUES (%s, 1, %s, %s, %s, NULL, NULL, %s, %s, now(), 'a test', now(), 'a test')",
                    (
                        story.story_id,
                        story.headline,
                        story.lead.model_dump_json(),
                        story.first_seen,
                        Jsonb(links),
                        story.first_seen,
                    ),
                )
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        shown = await page(SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope))
        await database.dispose()
    told = {story.headline: story.folded_in for story in shown.stories}
    publishers = ("example.org", "news.example.net", "wwwexample.com")
    assert told == {
        "Reported widely": tuple(
            FoldedIn(_member(0, link, Host(publisher)).link, Host(publisher))
            for link, publisher in zip(others, publishers, strict=True)
        ),
        "Reported once": (),
    }


# --- HTTP

PASSWORD = token_urlsafe(24)
CREDENTIALS = (
    ConsumerCredential(READER.name, "feed", sha256(PASSWORD.encode()).hexdigest()),
    ConsumerCredential(ConsumerName("an-agent"), "deliver", sha256(PASSWORD.encode()).hexdigest()),
)


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app")


def _basic(name: str, password: str) -> str:
    return f"Basic {b64encode(f'{name}:{password}'.encode()).decode()}"


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "Basic",
        "Basic !!",
        f"Bearer {PASSWORD}",
        _basic("a-reader", "wrong"),
        _basic("a-reader", ""),
        _basic("nobody", PASSWORD),
        _basic("an-agent", PASSWORD),
        _basic("a-reader", "é"),
    ],
    ids=["none", "bare", "garbled", "bearer", "wrong", "empty", "no-such-name", "other-scope", "not-ascii"],
)
async def test_a_wrong_login_gets_401(authorization: str | None) -> None:
    app = FastAPI()
    async with in_memory() as units:
        routes.install(
            app,
            query=FeedQuery(units, Titles()),
            interest=FeedQuery(units, Titles("interest"), kept_only=True),
            stories=StoriesQuery(units),
            directory=ConfiguredConsumers(CREDENTIALS),
            clock=ManualClock(NOW),
        )
        headers = {} if authorization is None else {"authorization": authorization}
        async with _client(app) as client:
            answer = await client.get("/feed.atom", headers=headers)
    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == 'Basic realm="news"'
    assert "etag" not in answer.headers


async def test_a_database_down_is_503() -> None:
    database = MemoryDatabase(ManualClock(NOW))
    database.available = False
    app = FastAPI()
    units = InMemoryUnitOfWork(database, memory_scope)
    routes.install(
        app,
        query=FeedQuery(units, Titles()),
        interest=FeedQuery(units, Titles("interest"), kept_only=True),
        stories=StoriesQuery(units),
        directory=ConfiguredConsumers(CREDENTIALS),
        clock=ManualClock(NOW),
    )
    async with _client(app) as client:
        answer = await client.get("/feed.atom", auth=("a-reader", PASSWORD))
    assert answer.status_code == 503


async def test_the_app_takes_a_story_and_serves_it(tmp_path: Path) -> None:
    token = token_urlsafe(24)
    consumers = tmp_path / "consumers.yaml"
    consumers.write_text(
        "".join(
            f"- {{name: {each.name}, scope: {each.scope}, password_sha256: {each.password_sha256}}}\n"
            for each in CREDENTIALS
        )
    )
    story = changed(1, "A story worth reading")
    event = {
        "authorization": f"Bearer {token}",
        "x-hop-protocol": "v1",
        "ce_id": str(EVENT),
        "ce_source": "story-desk",
        "ce_type": story.event_type,
        "ce_subject": story.subject(),
        "ce_time": NOW.isoformat(),
    }
    auth = ("a-reader", PASSWORD)
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        settings = ConsumerApiSettings(
            database_url=url,
            hop_token=SecretStr(token),
            consumers_file=consumers,
            feed_id="tag:news.example.com,2026:feed",
            public_url=cast("Any", "https://news.example.com/"),
        )
        app = create_app(settings)
        async with app.router.lifespan_context(app), _client(app) as client:
            taken = await client.post("/v1/events", headers=event, content=story.model_dump_json())
            first = await client.get("/feed.atom", auth=auth)
            again = await client.get("/feed.atom", auth=auth, headers={"if-none-match": first.headers["etag"]})
            metrics = (await client.get("/metrics")).text
            alive = await client.get("/healthz")

    assert (taken.status_code, taken.json()) == (200, {"status": 200, "emit": []})
    assert (first.status_code, first.headers["content-type"]) == (200, "application/atom+xml")
    assert b"<title>A story worth reading</title>" in first.content
    assert b'href="https://news.example.com/feed.atom"' in first.content
    assert (again.status_code, again.content) == (304, b"")
    assert again.headers["etag"] == first.headers["etag"]
    assert alive.status_code == 200
    (fetched,) = re.findall(r"^feed_last_fetched_timestamp_seconds (\S+)$", metrics, re.MULTILINE)
    assert float(fetched) > NOW.timestamp()


# --- Delivery: GET /v1/stories (scope deliver)

AGENT = Consumer(ConsumerName("an-agent"), "deliver")


async def stories(units: UnitOfWork[ConsumerApiScope], after: Told, limit: int = 100) -> StoriesPage:
    return await StoriesQuery(units).page(AGENT, after, limit)


async def test_stories_come_in_the_order_they_were_told_a_page_at_a_time(units: UnitOfWork[ConsumerApiScope]) -> None:
    await handle(units, changed(1, hours=3), changed(2, hours=1), changed(3, hours=2), changed(4, hours=2))
    first = await stories(units, since(None), limit=3)
    assert [each.story_id.int & 0xF for each in first.stories] == [2, 3, 4]
    assert first.more
    second = await stories(units, place_of(first.next), limit=3)
    assert ([each.story_id.int & 0xF for each in second.stories], second.more) == ([1], False)
    empty = await stories(units, place_of(second.next))
    assert (empty.stories, empty.next, empty.more) == ((), second.next, False), "the place is kept"


async def test_a_story_told_anew_comes_again_and_a_quiet_record_does_not(units: UnitOfWork[ConsumerApiScope]) -> None:
    told = changed(1, "Told")
    await handle(units, told)
    read = await stories(units, since(None))
    quiet = told.model_copy(update={"revision": 2, "member_count": 2})
    await handle(units, quiet)
    assert (await stories(units, place_of(read.next))).stories == ()
    retold = changed(1, "Told anew", version=3, hours=4)
    await handle(units, retold)
    (again,) = (await stories(units, place_of(read.next))).stories
    assert (again.headline, again.revision, again.told_at) == ("Told anew", 3, retold.told_at)


async def test_since_starts_at_a_time(units: UnitOfWork[ConsumerApiScope]) -> None:
    await handle(units, changed(1, hours=1), changed(2, hours=2))
    page = await stories(units, since(NOW + timedelta(hours=2)))
    assert [each.story_id for each in page.stories] == [changed(2).story_id]


async def test_a_reported_story_holds_what_the_entry_shows(units: UnitOfWork[ConsumerApiScope]) -> None:
    story = changed(1)
    other = _member(2, "https://www.example.org/2", Host("example.org"))
    grown = story.model_copy(update={"members": (*story.members, other), "member_count": 2})
    await handle(units, grown)
    (shown,) = (await stories(units, since(None))).stories
    assert (shown.story_id, shown.headline, shown.lead, shown.first_seen) == (
        story.story_id,
        story.headline,
        story.lead,
        story.first_seen,
    )
    assert [(each.link, each.publisher) for each in shown.reported_by] == [(other.link, Host("example.org"))]


async def test_only_a_deliver_credential_reads_stories() -> None:
    async with in_memory() as units:
        with pytest.raises(PermissionError):
            await StoriesQuery(units).page(READER, since(None), 10)
        with pytest.raises(ValueError, match="limit"):
            await StoriesQuery(units).page(AGENT, since(None), 0)


async def test_one_story_is_read_as_a_page_reports_it(units: UnitOfWork[ConsumerApiScope]) -> None:
    await handle(units, changed(1, "One"), changed(2, "Two"))
    page = await StoriesQuery(units).page(AGENT, since(None), 10)
    assert await StoriesQuery(units).one(AGENT, changed(2).story_id) == page.stories[1]
    assert await StoriesQuery(units).one(AGENT, changed(3).story_id) is None
    with pytest.raises(PermissionError):
        await StoriesQuery(units).one(READER, changed(1).story_id)


def test_a_cursor_reads_back_and_a_forged_one_is_refused() -> None:
    place = Told(NOW, changed(7).story_id)
    assert place_of(cursor_of(place)) == place
    for forged in ("", "not-base64!", cursor_of(place)[:-3], "MjAyNnwx"):
        with pytest.raises(ValueError, match="not a cursor"):
            place_of(forged)


async def test_the_route_serves_pages_and_refuses_what_it_cannot_read() -> None:
    app = FastAPI()
    async with in_memory() as units:
        await handle(units, changed(1, hours=1), changed(2, hours=2))
        routes.install(
            app,
            query=FeedQuery(units, Titles()),
            interest=FeedQuery(units, Titles("interest"), kept_only=True),
            stories=StoriesQuery(units),
            directory=ConfiguredConsumers(CREDENTIALS),
            clock=ManualClock(NOW),
        )
        auth = ("an-agent", PASSWORD)
        async with _client(app) as client:
            first = await client.get("/v1/stories", params={"limit": 1}, auth=auth)
            page = StoriesPage.model_validate(first.json())
            second = await client.get("/v1/stories", params={"after": page.next}, auth=auth)
            since_two = await client.get(
                "/v1/stories", params={"since": (NOW + timedelta(hours=2)).isoformat()}, auth=auth
            )
            both = await client.get("/v1/stories", params={"after": page.next, "since": NOW.isoformat()}, auth=auth)
            forged = await client.get("/v1/stories", params={"after": "forged"}, auth=auth)
            naive = await client.get("/v1/stories", params={"since": "2026-01-02T03:04:00"}, auth=auth)
            reader = await client.get("/v1/stories", auth=("a-reader", PASSWORD))
            too_many = await client.get("/v1/stories", params={"limit": 501}, auth=auth)
    assert (first.status_code, [s.story_id for s in page.stories], page.more) == (200, [changed(1).story_id], True)
    for answer in (second, since_two):
        assert [s.story_id for s in StoriesPage.model_validate(answer.json()).stories] == [changed(2).story_id]
    assert [each.status_code for each in (both, forged, naive, reader, too_many)] == [400, 400, 400, 401, 422]


# -- verdicts (IN1) ---------------------------------------------------------------------------------------------------


def judged(story: StoryChanged, outcome: str, *, seq: int, profile: int = 1) -> StoryJudged:
    return StoryJudged.model_validate(
        {
            "story_id": story.story_id,
            "seq": seq,
            "outcome": outcome,
            "story_version": story.version,
            "profile_version": profile,
            "score": 0 if outcome == "gone" else 0.7,
            "matched": [] if outcome == "gone" else ["releases"],
            "reason": None if outcome == "gone" else "matches software releases",
            "judged_at": NOW,
        }
    )


async def test_the_latest_verdict_is_kept_whatever_order_they_came_in(units: UnitOfWork[ConsumerApiScope]) -> None:
    story = changed(1)
    await handle(units, story, judged(story, "dropped", seq=3), judged(story, "kept", seq=2))
    (held,) = (await page(units)).stories
    assert held.verdict is not None
    assert (held.verdict.outcome, held.verdict.matched) == ("dropped", ("releases",))


async def test_a_verdict_before_its_story_is_kept_for_it(units: UnitOfWork[ConsumerApiScope]) -> None:
    story = changed(1)
    await handle(units, judged(story, "kept", seq=1), story)
    page_of = await stories(units, since(None))
    (reported,) = page_of.stories
    assert reported.verdict is not None
    assert reported.verdict.reason == "matches software releases"


async def test_kept_stories_only_leave_out_dropped_and_unjudged_ones(units: UnitOfWork[ConsumerApiScope]) -> None:
    liked, disliked, unjudged = changed(1, "Liked", hours=1), changed(2, "Disliked", hours=2), changed(3, "New")
    await handle(units, liked, disliked, unjudged, judged(liked, "kept", seq=1), judged(disliked, "dropped", seq=1))
    every = await units.run(ACTOR, lambda scope: scope.view.feed(200))
    interesting = await units.run(ACTOR, lambda scope: scope.view.feed(200, kept_only=True))
    assert {story.headline for story in every.stories} == {"Liked", "Disliked", "New"}
    assert [story.headline for story in interesting.stories] == ["Liked"]
    told = await units.run(ACTOR, lambda scope: scope.view.told_after(since(None), 100, kept_only=True))
    assert [story.headline for story in told] == ["Liked"]


async def test_a_story_dropped_after_a_profile_change_leaves_the_kept_stories(
    units: UnitOfWork[ConsumerApiScope],
) -> None:
    story = changed(1)
    await handle(units, story, judged(story, "kept", seq=1), judged(story, "dropped", seq=2, profile=2))
    interesting = await units.run(ACTOR, lambda scope: scope.view.feed(200, kept_only=True))
    assert interesting.stories == ()


async def test_a_gone_verdict_is_no_verdict(units: UnitOfWork[ConsumerApiScope]) -> None:
    story = changed(1)
    await handle(units, story, judged(story, "kept", seq=1), judged(story, "gone", seq=2))
    (held,) = (await page(units)).stories
    assert held.verdict is None
    assert not kept(held)


async def test_the_interest_feed_and_kept_stories_over_http() -> None:
    app = FastAPI()
    async with in_memory() as units:
        liked, disliked = changed(1, "Liked", hours=1), changed(2, "Disliked", hours=2)
        await handle(units, liked, disliked, judged(liked, "kept", seq=1), judged(disliked, "dropped", seq=1))
        routes.install(
            app,
            query=FeedQuery(units, Titles()),
            interest=FeedQuery(units, Titles("interest"), kept_only=True),
            stories=StoriesQuery(units),
            directory=ConfiguredConsumers(CREDENTIALS),
            clock=ManualClock(NOW),
        )
        async with _client(app) as client:
            every = await client.get("/feed.atom", auth=("a-reader", PASSWORD))
            interest = await client.get("/interest.atom", auth=("a-reader", PASSWORD))
            delivered = await client.get("/v1/stories", params={"kept": "true"}, auth=("an-agent", PASSWORD))
    assert set(every.content.decode().splitlines()) == {"Liked", "Disliked"}
    assert interest.content.decode().splitlines() == ["Liked"]
    assert interest.headers["etag"] != every.headers["etag"]
    assert [story.headline for story in StoriesPage.model_validate(delivered.json()).stories] == ["Liked"]
