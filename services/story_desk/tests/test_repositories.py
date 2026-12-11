"""``MeaningIndex`` and ``StoryRepository.save`` on Postgres, which is the only place their rules are written."""

import asyncio
import math
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

import story_desk
from checked_line.line import check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import EventId, Host, ItemId, SourceId, StoryId
from contracts.internal.events import Member
from contracts.published import Lead
from persistence.ports import Actor, EventCause, UnitOfWork
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.postgres import fresh_database
from primitives.result import Ok
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.domain.story import Story, joined, sighted
from story_desk.domain.versions import Version
from story_desk.ports import StoryDeskScope

pytestmark = pytest.mark.anyio

MIGRATIONS = Path(story_desk.__file__).parent / "migrations"
NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
ACTOR = Actor("story-desk", EventCause(EventId(UUID(int=1))))


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        made = connect(url)
        yield made
        await made.dispose()


def scopes(database: Database, model: str = "embed-1") -> UnitOfWork[StoryDeskScope]:
    return SqlUnitOfWork[StoryDeskScope](
        database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=2, embed_model=model)
    )


def member(number: int, revision: int = 1) -> Member:
    link = check_link(f"https://example.com/{number}")
    assert isinstance(link, Ok)
    return Member(
        item_id=ItemId(f"{number:064x}"),
        revision=revision,
        readable=True,
        source_id=SourceId("a-source"),
        publisher=Host("example.com"),
        link=link.value,
    )


def story(number: int) -> Story:
    line = check_line(UntrustedText(f"Story {number}"))
    assert isinstance(line, Ok)
    first = member(number)
    return Story(
        story_id=StoryId(UUID(int=number)),
        version=1,
        follows=None,
        headline=line.value,
        summary=(line.value, line.value),
        lead=Lead(url=first.link, publisher=first.publisher, readable=True),
        lead_item_id=first.item_id,
        members=(first,),
        versions=(frozenset({Version("1.2.3"), Version("v2.0")}), frozenset({Version("1.2.4")})),
        first_seen=NOW,
        last_seen=NOW,
    )


def towards(degrees: float) -> tuple[float, ...]:
    return (math.cos(math.radians(degrees)), math.sin(math.radians(degrees)))


async def test_the_nearest_stories_come_first_and_none_too_far(database: Database) -> None:
    units = scopes(database)

    async def fill(scope: StoryDeskScope) -> None:
        for number, degrees in ((1, 80), (2, 10), (3, 40), (4, 0), (5, 180)):
            assert await scope.stories.save(story(number), over=None) == "saved"
            await scope.index.put(StoryId(UUID(int=number)), towards(degrees))

    await units.run(ACTOR, fill)

    async def nearest(k: int, max_distance: float, length: float = 1.0) -> list[int]:
        asked = tuple(length * each for each in towards(0))
        found = await units.run(ACTOR, lambda scope: scope.index.nearest(asked, k=k, max_distance=max_distance))
        return [each.int for each in found]

    assert await nearest(5, 2.0) == [4, 2, 3, 1, 5]
    assert await nearest(2, 2.0) == [4, 2]
    assert await nearest(5, 0.3) == [4, 2, 3], "1 - cos 40 degrees is 0.23, 1 - cos 80 degrees 0.83"
    assert await nearest(5, 0.3, length=7.0) == [4, 2, 3], "a vector's length says nothing"
    found = await units.run(ACTOR, lambda scope: scope.index.get(StoryId(UUID(int=2))))
    assert found == pytest.approx(towards(10))


async def test_a_vector_is_replaced_and_is_of_one_model(database: Database) -> None:
    held = StoryId(UUID(int=1))

    async def write(scope: StoryDeskScope) -> None:
        assert await scope.index.embedding_models() == frozenset()
        await scope.stories.save(story(1), over=None)
        await scope.index.put(held, towards(0))
        await scope.index.put(held, towards(90))

    await scopes(database).run(ACTOR, write)
    near = await scopes(database).run(ACTOR, lambda scope: scope.index.nearest(towards(90), k=5, max_distance=0.1))
    assert near == (held,)

    other = scopes(database, "embed-2")
    assert await other.run(ACTOR, lambda scope: scope.index.nearest(towards(90), k=5, max_distance=2.0)) == ()
    assert await other.run(ACTOR, lambda scope: scope.index.get(held)) is None
    assert await other.run(ACTOR, lambda scope: scope.index.embedding_models()) == {"embed-1"}


async def test_vectors_of_another_length_are_not_compared(database: Database, caplog: pytest.LogCaptureFixture) -> None:
    """The endpoint serves another model under the old name: its vectors cannot be compared, and nothing stops."""
    old, now = StoryId(UUID(int=1)), StoryId(UUID(int=2))

    async def work(scope: StoryDeskScope) -> tuple[StoryId, ...]:
        for number, vector in ((1, (*towards(0), 0.0)), (2, towards(0))):
            await scope.stories.save(story(number), over=None)
            await scope.index.put(StoryId(UUID(int=number)), vector)
        assert await scope.index.nearest((*towards(0), 0.0), k=5, max_distance=2.0) == (old,)
        return await scope.index.nearest(towards(0), k=5, max_distance=2.0)

    assert await scopes(database).run(ACTOR, work) == (now,)
    assert "another model under that name" in caplog.text


def test_stories_made_before_versions_were_kept_have_those_of_their_headline() -> None:
    with fresh_database() as url:
        engine = create_engine(url.get_secret_value())
        with engine.begin() as connection:
            config = Config()
            config.set_main_option("script_location", str(MIGRATIONS))
            config.attributes["connection"] = connection
            command.upgrade(config, "0001")
            connection.execute(
                text(
                    "INSERT INTO stories (story_id, version, headline, lead, lead_item_id, first_seen, last_seen,"
                    " created_at, created_by, updated_at, updated_by) SELECT gen_random_uuid(), 1, 'Tool 1.2.304',"
                    " '{}', 'x', now(), now(), now(), 'a test', now(), 'a test'"
                )
            )
        upgrade_to_head(url, MIGRATIONS)
        with engine.begin() as connection:
            assert connection.execute(text("SELECT versions FROM stories")).scalar_one() == [["1.2.304"]]
        engine.dispose()


async def test_one_transaction_places_at_a_time(database: Database) -> None:
    units, inside, order = scopes(database), asyncio.Event(), list[str]()

    async def first(scope: StoryDeskScope) -> None:
        await scope.index.one_at_a_time()
        inside.set()
        assert await scope.index.nearest(towards(0), k=1, max_distance=1.0) == ()
        await asyncio.sleep(0.2)  # time for the other to go ahead, if nothing held it
        await scope.stories.save(story(1), over=None)
        await scope.index.put(StoryId(UUID(int=1)), towards(0))
        order.append("first")

    async def second(scope: StoryDeskScope) -> None:
        await inside.wait()
        await scope.index.one_at_a_time()
        order.append("second")
        assert len(await scope.index.nearest(towards(0), k=1, max_distance=1.0)) == 1, "it sees what the first wrote"

    await asyncio.gather(units.run(ACTOR, first), units.run(ACTOR, second))
    assert order == ["first", "second"]


async def test_a_story_is_written_over_the_version_it_was_read_at_only(database: Database) -> None:
    units, founded = scopes(database), story(1)
    grown = joined(founded, member(2), (), NOW, now=NOW)
    other = joined(founded, member(3), (), NOW, now=NOW)

    async def save(changed: Story, over: int | None) -> str:
        return await units.run(ACTOR, lambda scope: scope.stories.save(changed, over=over))

    assert await save(grown, founded.version) == "moved", "it is not held yet"
    assert await save(founded, None) == "saved"
    assert await save(founded, None) == "moved", "another transaction has founded it"
    assert await save(grown, founded.version) == "saved"
    assert await save(other, founded.version) == "moved", "another transaction has written it since"
    assert await units.run(ACTOR, lambda scope: scope.stories.get(founded.story_id)) == grown

    newer = replace(grown, version=grown.version + 1, members=(member(1), member(2, revision=5)))
    assert await save(newer, grown.version) == "saved"
    assert await units.run(ACTOR, lambda scope: scope.stories.get(founded.story_id)) == newer


async def test_a_story_is_read_afresh_within_a_transaction(database: Database) -> None:
    """What another transaction has just committed is what a second try writes over."""
    units, founded = scopes(database), story(1)
    await units.run(ACTOR, lambda scope: scope.stories.save(founded, over=None))
    later = sighted(founded, datetime(2026, 1, 3, tzinfo=UTC), now=NOW)

    async def work(scope: StoryDeskScope) -> None:
        assert await scope.stories.get(founded.story_id) == founded
        await units.run(ACTOR, lambda elsewhere: elsewhere.stories.save(later, over=founded.version))
        assert await scope.stories.save(later, over=founded.version) == "moved"
        assert await scope.stories.get(founded.story_id) == later

    await units.run(ACTOR, work)
