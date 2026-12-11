"""Story desk's handlers behind the real intake: the same tests over in-memory repositories and over Postgres as the
service's own revisions make it."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Any, Final, Literal

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update

import story_desk
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import EventId, Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle, StoryChanged
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake
from persistence.ports import Actor, CommandCause, StoredReplies, UnitOfWork, WaitingWork
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.memory import (
    InMemoryStoredReplies,
    InMemoryUnitOfWork,
    InMemoryWaitingWork,
    ManualClock,
    MemoryDatabase,
    MemoryTransaction,
    Table,
)
from persistence.testing.postgres import fresh_database
from primitives.result import Ok
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import HeldEvidenceRow, HeldSightingRow, MemberRow, StoryRow
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler
from story_desk.app.placers import LinkPlacer
from story_desk.domain.headline import ANY_ITEM_EVENT
from story_desk.domain.identity import story_id_of
from story_desk.domain.placement import NewStory
from story_desk.domain.story import Story, as_event, next_version
from story_desk.ports import Placement, Placer, ReadyItem, StoryDeskScope

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
FIRST: Final = next_version(None, NOW)
"""The version of a story founded now."""
TOKEN = token_urlsafe(24)
MAX_ATTEMPTS = 2
OPERATOR = Actor("story-desk", CommandCause("look"))

SIGHTINGS: Final = Table[tuple[ItemId, ReadId], ItemSeen]("held_sightings")
EVIDENCE: Final = Table[ItemId, ItemEvidence]("held_evidence")
STORIES: Final = Table[StoryId, Story]("stories")


class MemoryHeld:
    def __init__(self, transaction: MemoryTransaction, stories: "MemoryStories") -> None:
        self._sightings = transaction.rows(SIGHTINGS)
        self._evidence = transaction.rows(EVIDENCE)
        self._stories = stories

    async def hold_sighting(self, sighting: ItemSeen) -> Literal["new", "held"]:
        key = (sighting.item_id, sighting.read_id)
        if self._sightings.get(key) is not None:
            return "held"
        self._sightings.insert(key, sighting)
        return "new"

    async def hold_evidence(self, evidence: ItemEvidence) -> Literal["newer", "stale"]:
        held = self._evidence.get(evidence.item_id)
        if held is not None and held.revision >= evidence.revision:
            return "stale"
        self._evidence.put(evidence.item_id, evidence)
        return "newer"

    async def ready(self, item_id: ItemId, *, arriving: ItemSeen | ItemEvidence | None = None) -> ReadyItem | None:
        if await self._stories.story_of_item(item_id) is not None:
            return None
        sightings = [held.row for (each, _), held in self._sightings.items() if each == item_id]
        evidence = [held.row for each, held in self._evidence.items() if each == item_id]
        if isinstance(arriving, ItemSeen):
            sightings.append(arriving)
        elif arriving is not None:
            evidence.append(arriving)
        return ReadyItem.of(sightings, evidence)


class MemoryStories:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._stories = transaction.rows(STORIES)

    async def story_of_item(self, item_id: ItemId) -> StoryId | None:
        holding = [
            (member.revision, story_id)
            for story_id, held in self._stories.items()
            for member in held.row.members
            if member.item_id == item_id
        ]
        return max(holding)[1] if holding else None

    async def get(self, story_id: StoryId) -> Story | None:
        return self._stories.get(story_id)

    async def save(self, story: Story) -> None:
        self._stories.put(story.story_id, story)


@dataclass(frozen=True, slots=True)
class MemoryScope:
    replies: StoredReplies
    held: MemoryHeld
    stories: MemoryStories
    waiting: WaitingWork


def memory_scope(transaction: MemoryTransaction) -> StoryDeskScope:
    stories = MemoryStories(transaction)
    return MemoryScope(
        replies=InMemoryStoredReplies(transaction),
        held=MemoryHeld(transaction, stories),
        stories=stories,
        waiting=InMemoryWaitingWork(transaction, max_attempts=MAX_ATTEMPTS),
    )


class Desk:
    """The service over one persistence adapter, given events as the hop would."""

    def __init__(
        self,
        units: UnitOfWork[StoryDeskScope],
        placer: Placer | None = None,
        *,
        prepare_units: UnitOfWork[StoryDeskScope] | None = None,
    ) -> None:
        self.units = units
        reads = prepare_units or units
        self.clock = ManualClock(NOW)
        placer = placer or LinkPlacer()
        emitter = Emitter("story-desk", self.clock)
        self._intake = Intake[StoryDeskScope](
            service="story-desk",
            token=SecretStr(TOKEN),
            routes=[
                Route(ItemSeen, ItemSeenHandler(placer, reads, emitter, self.clock)),
                Route(ItemEvidence, ItemEvidenceHandler(placer, reads, emitter, self.clock)),
            ],
            unit_of_work=units,
            clock=self.clock,
        )

    async def receive(self, payload: ItemSeen | ItemEvidence, event_id: EventId | None = None) -> bytes:
        headers = {
            "authorization": f"Bearer {TOKEN}",
            "x-hop-protocol": "v1",
            "ce_id": str(event_id or self.clock.new_id()),
            "ce_source": "sourcing",
            "ce_type": payload.event_type,
            "ce_subject": payload.subject(),
            "ce_time": NOW.isoformat(),
        }
        status, body = await self._intake.receive(headers, payload.model_dump_json().encode())
        assert status == 200, body
        return body

    async def take(self, payload: ItemSeen | ItemEvidence) -> list[StoryChanged]:
        """The stories the event changed, as the next service decodes them."""
        emitted = json.loads(await self.receive(payload))["emit"]
        assert all(event["topic"] == "stories" for event in emitted)
        return [StoryChanged.model_validate(event["envelope"]["data"]) for event in emitted]

    async def look[T](self, at: Callable[[StoryDeskScope], Awaitable[T]]) -> T:
        return await self.units.run(OPERATOR, at)

    async def story_of(self, item_id: ItemId) -> Story | None:
        async def at(scope: StoryDeskScope) -> Story | None:
            story_id = await scope.stories.story_of_item(item_id)
            return None if story_id is None else await scope.stories.get(story_id)

        return await self.look(at)

    async def waiting(self) -> list[tuple[str, str]]:
        """What waits, without counting an attempt."""

        class Rollback(Exception):
            pass

        seen: list[tuple[str, str]] = []

        async def at(scope: StoryDeskScope) -> None:
            seen.extend((each.subject, each.reason) for each in await scope.waiting.due(ANY_ITEM_EVENT))
            raise Rollback

        with pytest.raises(Rollback):
            await self.look(at)
        return seen


@asynccontextmanager
async def in_memory() -> AsyncIterator[UnitOfWork[StoryDeskScope]]:
    yield InMemoryUnitOfWork(MemoryDatabase(ManualClock(NOW)), memory_scope)


@asynccontextmanager
async def on_postgres() -> AsyncIterator[UnitOfWork[StoryDeskScope]]:
    with fresh_database() as url:
        upgrade_to_head(url, Path(story_desk.__file__).parent / "migrations")
        database = connect(url)
        yield SqlUnitOfWork[StoryDeskScope](
            database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=MAX_ATTEMPTS)
        )
        await database.dispose()


@pytest.fixture(params=[in_memory, on_postgres], ids=["memory", "postgres"])
async def units(request: pytest.FixtureRequest) -> AsyncIterator[UnitOfWork[StoryDeskScope]]:
    param: Any = request.param
    async with param() as made:
        yield made


@pytest.fixture
def desk(units: UnitOfWork[StoryDeskScope]) -> Desk:
    return Desk(units)


def seen(name: str = "a", *, read: int = 0, source: str = "a-source") -> ItemSeen:
    link = check_link(f"https://example.com/{name}")
    assert isinstance(link, Ok)
    at = NOW + timedelta(hours=read)
    return ItemSeen(
        item_id=ItemId(sha256(link.value.encode()).hexdigest()),
        read_id=ReadId(f"{source}@{at:%Y-%m-%dT%H:%MZ}"),
        link=link.value,
        source_id=SourceId(source),
        publisher=Host("example.com"),
        title=UntrustedText(f"{name} <b>as listed</b>"),
        excerpt=None if read else UntrustedText("what the source\x00 says"),
        sighted_at=at,
    )


def called(title: str, since: int = 1, *, source: str = "a-source") -> SourceTitle:
    return SourceTitle(source_id=SourceId(source), title=UntrustedText(title), since=since)


def evidence(
    name: str = "a", title: str = "A title | Site", *, revision: int = 1, text: str = "text", readable: bool = True
) -> ItemEvidence:
    return ItemEvidence(
        item_id=seen(name).item_id,
        revision=revision,
        source_titles=(called(seen(name).title.untrusted_str()),),
        title=UntrustedText(title),
        title_since=1,
        text=UntrustedText(text if readable else ""),
        readable=readable,
    )


@pytest.mark.parametrize(
    "order", [(seen(), evidence()), (evidence(), seen())], ids=["sighting-first", "evidence-first"]
)
async def test_an_item_becomes_a_story_once_both_halves_are_held(
    desk: Desk, order: tuple[ItemSeen | ItemEvidence, ItemSeen | ItemEvidence]
) -> None:
    first, second = order
    assert await desk.take(first) == []
    (story,) = await desk.take(second)

    assert (story.story_id, story.version) == (story_id_of(seen().item_id, 1, held=False), FIRST)
    assert (story.headline, story.summary, story.follows) == ("A title", (), None)
    assert (story.lead.url, story.lead.publisher, story.lead.readable) == ("https://example.com/a", "example.com", True)
    assert story.lead_item_id == seen().item_id
    (member,) = story.members
    assert (member.item_id, member.source_id) == (seen().item_id, "a-source")
    assert (member.revision, member.readable) == (1, True)
    assert member.link == "https://example.com/a"
    assert story.first_seen == story.last_seen == NOW
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert as_event(held) == story


async def test_a_held_link_seen_again_is_kept_and_not_told(desk: Desk) -> None:
    """That it was seen again is Story desk's own knowledge: nothing a reader sees of the story has changed."""
    await desk.take(seen(read=1))
    (story,) = await desk.take(evidence())

    for again in (seen(read=2), seen(read=3, source="another"), seen(read=2, source="another"), seen(read=0)):
        assert await desk.take(again) == []
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert (held.story_id, held.members, held.headline) == (story.story_id, story.members, story.headline)
    assert (held.first_seen, held.last_seen) == (NOW, NOW + timedelta(hours=3))


async def test_another_event_with_a_held_sighting_changes_nothing(desk: Desk) -> None:
    await desk.take(seen())
    await desk.take(evidence())
    assert await desk.take(seen()) == []
    assert await desk.take(evidence()) == []


async def test_the_same_events_make_the_same_story_in_an_empty_desk() -> None:
    made: list[StoryId] = []
    for _ in range(2):
        async with in_memory() as units:
            desk = Desk(units)
            await desk.take(seen())
            (story,) = await desk.take(evidence())
            made.append(story.story_id)
    assert made[0] == made[1]


@pytest.mark.parametrize(
    ("events", "revision"),
    [
        ((seen(), evidence(), evidence(revision=2)), 1),
        ((seen(), evidence(revision=2), evidence()), 2),
        ((evidence(), evidence(revision=2), seen()), 2),
        ((seen(), evidence(title="Ask @someone"), evidence(revision=2)), 2),
    ],
    ids=["in-order", "newer-first", "sighting-last", "waited-until-the-newer-one"],
)
async def test_an_items_first_story_has_one_id_whichever_text_founded_it(
    desk: Desk, events: tuple[ItemSeen | ItemEvidence, ...], revision: int
) -> None:
    """The order is the timing's: the hop has several events of a partition handled at once, and an item can wait. The
    member says which text it was: what comes later is compared with that."""
    (story,) = [story for event in events for story in await desk.take(event)]
    assert story.story_id == story_id_of(seen().item_id, 1, held=False)
    assert [member.revision for member in story.members] == [revision]
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert held.members == story.members


async def test_a_page_without_a_title_of_its_own_is_headed_by_its_sources(desk: Desk) -> None:
    await desk.take(seen())
    named = evidence(title=" ", readable=False).model_copy(update={"source_titles": (called("As listed"),)})
    (story,) = await desk.take(named)
    assert story.headline == "As listed"


@pytest.mark.parametrize(
    ("page_since", "sources", "headline"),
    [
        (1, [called("Tool 1.2.305", 2)], "Tool 1.2.305"),
        (2, [called("Tool 1.2.305", 2)], "Tool 1.2.304"),
        (3, [called("Tool 1.2.305", 2)], "Tool 1.2.304"),
        (1, [called("", 2), called("Tool 1.2.303", 1, source="another")], "Tool 1.2.304"),
    ],
    ids=["its-source-renamed-it", "both-at-once", "the-page-after-it", "a-source-with-no-title"],
)
async def test_an_item_is_headed_by_the_title_that_changed_last(
    desk: Desk, page_since: int, sources: list[SourceTitle], headline: str
) -> None:
    await desk.take(seen())
    said = evidence(title="Tool 1.2.304", revision=3)
    (story,) = await desk.take(said.model_copy(update={"title_since": page_since, "source_titles": tuple(sources)}))
    assert story.headline == headline


async def test_what_evidence_says_is_held_whole(desk: Desk) -> None:
    titles = (called("Another's", 3, source="another"), called("As listed"))
    said = evidence(revision=3).model_copy(update={"title_since": 2, "source_titles": titles})
    await desk.take(said)
    ready = await desk.look(lambda scope: scope.held.ready(seen().item_id, arriving=seen()))
    assert ready is not None
    assert ready.evidence == said


async def test_a_page_that_could_not_be_read_founds_a_story_by_its_title(desk: Desk) -> None:
    await desk.take(seen())
    (story,) = await desk.take(evidence(readable=False))
    (member,) = story.members
    assert (member.revision, member.readable, story.lead.readable) == (1, False, False)
    assert story.story_id == story_id_of(seen().item_id, 1, held=False)
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert held.members == story.members, "what tells a first text from another one is kept"


class Follower:
    """Founds a story that follows another item's, as a judge that calls it a development would."""

    def __init__(self, follows: StoryId) -> None:
        self._follows = follows

    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement:
        placed = await LinkPlacer().place(item, held_story, attempt)
        return replace(placed, outcome=NewStory(follows=self._follows))


async def test_an_items_first_story_can_follow_another_items(units: UnitOfWork[StoryDeskScope]) -> None:
    followed = story_id_of(seen("b").item_id, 1, held=False)
    desk = Desk(units, Follower(followed))
    await desk.take(seen())
    (story,) = await desk.take(evidence(revision=2))
    assert (story.follows, story.story_id) == (followed, story_id_of(seen().item_id, 1, held=False))
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert held.follows == followed


async def test_an_item_with_two_texts_is_in_two_stories_and_the_newest_is_its_own(desk: Desk) -> None:
    """The stories a changed page makes; that they are made is S2's."""
    await desk.take(seen())
    (story,) = await desk.take(evidence())
    (member,) = story.members

    async def follow(scope: StoryDeskScope) -> None:
        held = await scope.stories.get(story.story_id)
        assert held is not None
        newer = member.model_copy(update={"revision": 2})
        await scope.stories.save(
            replace(held, story_id=story_id_of(member.item_id, 2, held=True), follows=held.story_id, members=(newer,))
        )

    await desk.look(follow)
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert (held.follows, held.members[0].revision) == (story.story_id, 2)


async def test_what_the_source_says_is_held_with_the_sighting(desk: Desk) -> None:
    await desk.take(seen())
    ready = await desk.look(lambda scope: scope.held.ready(seen().item_id, arriving=evidence(readable=False)))
    assert ready is not None
    assert ready.evidence == evidence(readable=False)
    said = ready.sighting
    assert said.title.untrusted_str() == "a <b>as listed</b>"
    assert said.excerpt is not None
    assert said.excerpt.untrusted_str().startswith("what the source")


async def test_a_repeat_gets_the_first_reply(desk: Desk) -> None:
    await desk.take(seen())
    event_id = EventId(desk.clock.new_id())
    first = await desk.receive(evidence(), event_id)
    await desk.take(seen(read=1))
    assert await desk.receive(evidence(), event_id) == first


async def test_sightings_before_the_evidence_count(desk: Desk) -> None:
    """The fetch failed first, so the item was seen twice before its evidence came; the sightings out of order."""
    await desk.take(seen(read=1))
    await desk.take(seen(read=0))
    (story,) = await desk.take(evidence())
    assert (story.first_seen, story.last_seen) == (NOW, NOW + timedelta(hours=1))


async def test_different_links_are_different_stories(desk: Desk) -> None:
    for name in ("a", "b"):
        await desk.take(seen(name))
    (one,), (two,) = await desk.take(evidence("a")), await desk.take(evidence("b"))
    assert one.story_id != two.story_id


async def test_newer_evidence_of_a_placed_item_is_held_and_its_story_stays(desk: Desk) -> None:
    await desk.take(seen())
    (story,) = await desk.take(evidence())
    assert await desk.take(evidence(title="Another title", revision=2)) == []
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert as_event(held) == story
    assert await desk.look(lambda scope: scope.held.hold_evidence(evidence(revision=2))) == "stale"


async def test_both_halves_at_once_place_the_item_once(units: UnitOfWork[StoryDeskScope]) -> None:
    """Each half is prepared while neither is held; whichever commits second finds the other and goes round again."""
    met = asyncio.Barrier(2)

    class Meeting:
        """Both first rounds read before either commits."""

        def __init__(self) -> None:
            self.rounds = 0

        async def run[T](
            self, actor: Actor, work: Callable[[StoryDeskScope], Awaitable[T]], *, subject: str | None = None
        ) -> T:
            answer = await units.run(actor, work, subject=subject)
            self.rounds += 1
            if self.rounds <= 2:
                await met.wait()
            return answer

    meeting = Meeting()
    desk = Desk(units, prepare_units=meeting)
    replies = await asyncio.gather(desk.take(seen()), desk.take(evidence()))
    assert sorted(len(reply) for reply in replies) == [0, 1]
    assert meeting.rounds == 3, "one of the two was prepared again"


async def test_a_sighting_prepared_before_its_item_was_placed_still_counts(
    units: UnitOfWork[StoryDeskScope],
) -> None:
    """It found neither half; before it was applied, another sighting and the evidence placed the item."""
    late = seen(read=5)
    elsewhere = Desk(units)
    elsewhere.clock.advance(timedelta(minutes=1))  # events of its own ids
    founded = next_version(None, elsewhere.clock.now())
    rounds: list[int] = []

    class Overtaken:
        async def run[T](
            self, actor: Actor, work: Callable[[StoryDeskScope], Awaitable[T]], *, subject: str | None = None
        ) -> T:
            answer = await units.run(actor, work, subject=subject)
            rounds.append(1)
            if len(rounds) == 1:
                await elsewhere.take(seen())
                await elsewhere.take(evidence())
            return answer

    desk = Desk(units, prepare_units=Overtaken())
    assert await desk.take(late) == []
    story = await desk.story_of(late.item_id)
    assert story is not None
    assert (story.version, story.first_seen, story.last_seen) == (founded + 1, NOW, late.sighted_at)
    assert len(rounds) == 2


async def test_waiting_work_of_an_item_that_has_its_story_is_dropped(desk: Desk) -> None:
    await desk.take(seen())
    await desk.take(evidence())
    await desk.look(lambda scope: scope.waiting.park(seen().item_id, "line-refused-mention", ANY_ITEM_EVENT))
    assert await desk.take(seen("b")) == []
    assert await desk.waiting() == []
    assert await desk.look(lambda scope: scope.waiting.park(seen().item_id, "x", ANY_ITEM_EVENT)) == "parked"


async def test_a_refused_headline_waits_and_the_topic_moves_on(desk: Desk) -> None:
    await desk.take(seen())
    assert await desk.take(evidence(title="Ask @someone")) == []
    assert await desk.story_of(seen().item_id) is None
    assert await desk.waiting() == [(seen().item_id, "line-refused-mention")]

    await desk.take(seen("b"))
    (other,) = await desk.take(evidence("b"))
    assert other.headline == "A title"


async def test_newer_evidence_places_a_waiting_item(desk: Desk) -> None:
    await desk.take(seen())
    await desk.take(evidence(title="Ask @someone"))
    (story,) = await desk.take(evidence(title="A better title", revision=2))
    assert story.headline == "A better title"
    assert await desk.waiting() == []


async def test_a_waiting_item_is_given_up_after_its_attempts(desk: Desk) -> None:
    await desk.take(seen())
    await desk.take(evidence(title="Ask @someone"))
    for read in range(MAX_ATTEMPTS):
        assert len(await desk.waiting()) == 1
        await desk.take(seen("b", read=read))
    assert await desk.waiting() == []
    assert await desk.look(lambda scope: scope.waiting.park(seen().item_id, "x", ANY_ITEM_EVENT)) == "lost"


class LaterRelease:
    """Places what ``LinkPlacer`` refuses, as a release that reads titles otherwise would."""

    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement:
        readable = item.evidence.model_copy(update={"title": UntrustedText("A title")})
        return await LinkPlacer().place(replace(item, evidence=readable), held_story, attempt)


async def test_any_item_event_resumes_a_waiting_item(units: UnitOfWork[StoryDeskScope]) -> None:
    before, after = Desk(units), Desk(units, LaterRelease())
    await before.take(seen())
    await before.take(evidence(title="Ask @someone"))

    after.clock.advance(timedelta(minutes=1))
    (resumed,) = await after.take(seen("b"))
    assert resumed.lead_item_id == seen().item_id
    assert await after.waiting() == []
    await after.take(seen(read=1))
    moved = await after.story_of(seen().item_id)
    assert moved is not None
    assert (moved.story_id, moved.last_seen) == (resumed.story_id, NOW + timedelta(hours=1))


async def test_waiting_items_resumed_by_each_others_events_are_placed_once() -> None:
    """Rows locked by one transaction and wanted by another: only Postgres shows it."""
    names = ("a", "b", "c", "d")
    async with on_postgres() as units:
        after = Desk(units, LaterRelease())

        async def park(scope: StoryDeskScope) -> None:
            for name in names:
                await scope.held.hold_sighting(seen(name))
                await scope.held.hold_evidence(evidence(name))
                await scope.waiting.park(seen(name).item_id, "line-refused-mention", ANY_ITEM_EVENT)

        await after.look(park)
        after.clock.advance(timedelta(minutes=1))
        replies = await asyncio.gather(*(after.take(seen(name, read=1)) for name in names))
        told = [story for reply in replies for story in reply]
        stories = [await after.story_of(seen(name).item_id) for name in names]
    assert len({story.story_id for story in told}) == len(told) == len(names)
    assert [story.last_seen for story in stories if story] == [NOW + timedelta(hours=1)] * len(names)


async def test_a_page_with_a_nul_character_is_held(desk: Desk) -> None:
    await desk.take(seen())
    (story,) = await desk.take(evidence(text="be\x00fore"))
    assert story.headline == "A title"


async def test_every_record_names_the_event_that_wrote_it() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, Path(story_desk.__file__).parent / "migrations")
        database = connect(url)
        desk = Desk(
            SqlUnitOfWork[StoryDeskScope](
                database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=MAX_ATTEMPTS)
            )
        )
        await desk.take(seen())
        placed, moved = EventId(desk.clock.new_id()), EventId(desk.clock.new_id())
        await desk.receive(evidence(), placed)
        await desk.receive(seen(read=1), moved)
        async with database.sessions() as session:
            story = (await session.scalars(select(StoryRow))).one()
            member = (await session.scalars(select(MemberRow))).one()
            held = (await session.scalars(select(HeldEvidenceRow))).one()
        await database.dispose()
    by, then = f"story-desk/event:{placed}", f"story-desk/event:{moved}"
    assert (story.created_by, story.updated_by) == (by, then)
    assert (member.created_by, member.updated_by) == (by, by)
    assert (held.created_by, held.updated_by) == (by, by)


async def test_stored_values_that_are_refused_stop_nothing() -> None:
    """A release made the checks stricter: the story and the waiting item they are in stand still, every event is
    handled, and the waiting item ends lost and counted."""
    with fresh_database() as url:
        upgrade_to_head(url, Path(story_desk.__file__).parent / "migrations")
        database = connect(url)
        desk = Desk(
            SqlUnitOfWork[StoryDeskScope](
                database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=MAX_ATTEMPTS)
            )
        )
        await desk.take(seen("told"))
        await desk.take(evidence("told"))
        await desk.take(seen("waits"))
        await desk.take(evidence("waits", title="Ask @someone"))
        async with database.engine.begin() as connection:
            await connection.execute(update(StoryRow).values(headline="<b>no longer allowed</b>"))
            await connection.execute(update(HeldSightingRow).values(link="http://example.com/no-longer-allowed"))

        assert await desk.take(seen("told", read=1)) == []
        for read in range(2, 2 + MAX_ATTEMPTS):
            assert await desk.take(seen("told", read=read)) == []
        waits = seen("waits").item_id
        assert await desk.look(lambda scope: scope.waiting.park(waits, "x", ANY_ITEM_EVENT)) == "lost"
        await database.dispose()
