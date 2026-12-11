"""Story desk's handlers behind the real intake, over Postgres as the service's own revisions make it and a model that
answers as a test tells it. What is near, and who wins of two events at once, is decided in SQL: no fake repeats it."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Final, cast

import pytest
from prometheus_client import REGISTRY
from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, select, update

import story_desk
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import EventId, Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle, StoryChanged
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake
from models.port import JudgeDatum, JudgeTask, ModelError, PromptRef, Vector
from persistence.ports import Actor, CommandCause, Parked, UnitOfWork
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.memory import ManualClock
from persistence.testing.postgres import fresh_database
from primitives.result import Err, Ok, Result
from story_desk.adapters.metrics import StoryDeskMetrics
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import HeldEvidenceRow, HeldSightingRow, MemberRow, StoryRow, StoryVectorRow
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler
from story_desk.app.placers import JudgedPlacer
from story_desk.domain.headline import ANY_ITEM_EVENT, HeadlineAnswer
from story_desk.domain.identity import story_id_of
from story_desk.domain.placement import Development, New, Same, SameStoryAnswer
from story_desk.domain.story import Story, as_event, next_version
from story_desk.ports import StoryDeskScope

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
FIRST: Final = next_version(None, NOW)
"""The version of a story founded now."""
TOKEN = token_urlsafe(24)
MAX_ATTEMPTS = 2
OPERATOR = Actor("story-desk", CommandCause("look"))

type Asked = Mapping[str, JudgeDatum]
type Verdict = Same | Development | New


def _offered(asked: Asked) -> tuple[StoryId, ...]:
    return cast("tuple[StoryId, ...]", asked["offered"])


def _likeliest(asked: Asked) -> StoryId:
    """The story of the item's own address, else the nearest."""
    return cast("tuple[StoryId, ...]", asked.get("last_story_of_this_address", _offered(asked)))[0]


def same(asked: Asked) -> Verdict:
    return Same(story_id=_likeliest(asked))


def development(asked: Asked) -> Verdict:
    return Development(follows=_likeliest(asked))


def new(asked: Asked) -> Verdict:
    return New()


def text_of(datum: JudgeDatum) -> str:
    assert isinstance(datum, UntrustedText)
    return datum.untrusted_str()


class Models:
    """The model port. Two texts mean the same when their first words do; the verdict is the test's, and a headline is
    the title it is told to go by."""

    def __init__(self, verdict: Callable[[Asked], Verdict] = new) -> None:
        self.verdict = verdict
        self.fails: ModelError | None = None
        self.fails_at: str | None = None
        """When set, only a request that holds this text fails."""
        self.embedded: list[str] = []
        self.judged: list[Asked] = []
        self.told: list[Asked] = []
        self.meet: asyncio.Barrier | None = None
        """When set, the next judgements, as many as it has places, are answered together."""
        self._axes: dict[str, int] = {}

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        self.embedded += (said := [text.untrusted_str() for text in texts])
        failed = self._failed(said)
        return Err(failed) if failed else Ok(tuple(self._vector(text) for text in said))

    def _failed(self, said: object) -> ModelError | None:
        return self.fails if self.fails_at is None or self.fails_at in str(said) else None

    def _vector(self, text: str) -> Vector:
        axis = self._axes.setdefault(text.split()[0].lower(), len(self._axes))
        return tuple(float(place == axis) for place in range(64))

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        if self.meet is not None:
            await self.meet.wait()
            self.meet = None
        if failed := self._failed(
            [datum.untrusted_str() for datum in task.data.values() if hasattr(datum, "untrusted_str")]
        ):
            return Err(failed)
        answer: BaseModel
        if task.answer is SameStoryAnswer:
            self.judged.append(task.data)
            answer = SameStoryAnswer(answer=self.verdict(task.data))
        else:
            self.told.append(task.data)
            title = text_of(task.data["title_1"]).split(" | ")[0]
            answer = HeadlineAnswer(headline=UntrustedText(title), summary=(UntrustedText(f"About {title}"),))
        return Ok(cast("A", answer))


def placer(models: Models, units: UnitOfWork[StoryDeskScope]) -> JudgedPlacer:
    return JudgedPlacer(
        models=models,
        units=units,
        nearest_k=5,
        max_distance=0.35,
        same_story_prompt=PromptRef("same-story", "1", "Which story is it?"),
        headline_prompt=PromptRef("headline", "1", "What happened?"),
    )


class Desk:
    """The service over one persistence adapter, given events as the hop would."""

    def __init__(
        self,
        units: UnitOfWork[StoryDeskScope],
        *,
        models: Models | None = None,
        prepare_units: UnitOfWork[StoryDeskScope] | None = None,
    ) -> None:
        self.units = units
        self.models = models or Models()
        reads = prepare_units or units
        self.clock = ManualClock(NOW)
        places = placer(self.models, units)
        emitter = Emitter("story-desk", self.clock)
        self._intake = Intake[StoryDeskScope](
            service="story-desk",
            token=SecretStr(TOKEN),
            routes=[
                Route(ItemSeen, ItemSeenHandler(places, reads, emitter, self.clock)),
                Route(ItemEvidence, ItemEvidenceHandler(places, reads, emitter, self.clock)),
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

    async def told(self, *payloads: ItemSeen | ItemEvidence) -> list[StoryChanged]:
        """What several events changed, one after another."""
        return [story for payload in payloads for story in await self.take(payload)]

    async def waiting(self) -> Parked | None:
        """The waiting item tried longest ago."""
        return await self.look(lambda scope: scope.waiting.oldest(ANY_ITEM_EVENT))


def scopes(database: Database) -> UnitOfWork[StoryDeskScope]:
    return SqlUnitOfWork[StoryDeskScope](
        database,
        lambda session: SqlStoryDeskScope(session, waiting_max_attempts=MAX_ATTEMPTS, embed_model="embed-1"),
    )


@asynccontextmanager
async def migrated() -> AsyncIterator[Database]:
    with fresh_database() as url:
        upgrade_to_head(url, Path(story_desk.__file__).parent / "migrations")
        database = connect(url)
        yield database
        await database.dispose()


@pytest.fixture
async def units() -> AsyncIterator[UnitOfWork[StoryDeskScope]]:
    async with migrated() as database:
        yield scopes(database)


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
    assert (story.headline, story.summary, story.follows) == ("A title", ("About A title",), None)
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
        async with migrated() as database:
            desk = Desk(scopes(database))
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
    ],
    ids=["in-order", "newer-first", "sighting-last"],
)
async def test_an_items_first_story_has_one_id_whichever_text_founded_it(
    desk: Desk, events: tuple[ItemSeen | ItemEvidence, ...], revision: int
) -> None:
    """The order is the timing's: the hop has several events of a partition handled at once, and an item can wait. The
    member says which text it was: what comes later is compared with that."""
    desk.models.verdict = same
    (story,) = [story for event in events for story in await desk.take(event)]
    assert story.story_id == story_id_of(seen().item_id, 1, held=False)
    assert [member.revision for member in story.members] == [revision]
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert (held.story_id, held.members[0].revision) == (story.story_id, 2)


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
    """Near each other, and the judge says that they are two pieces of news."""
    (one,), (two,) = await desk.told(seen("a"), evidence("a")), await desk.told(seen("b"), evidence("b"))
    assert one.story_id != two.story_id
    assert [_offered(asked) for asked in desk.models.judged] == [(one.story_id,)]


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
    desk.models.verdict = same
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


OLD, NEW = "Tool 1.2.304", "Tool 1.2.305"


def said(
    page: tuple[str, int], *sources: tuple[str, int], name: str = "a", revision: int = 1, text: str | None = "text"
) -> ItemEvidence:
    """What an address says: its page's title and each source's, each with the revision that brought it; ``text`` is
    ``None`` when the page cannot be read."""
    return ItemEvidence(
        item_id=seen(name).item_id,
        revision=revision,
        source_titles=tuple(
            called(title, since, source="a-source" if place == 0 else f"source-{place}")
            for place, (title, since) in enumerate(sources)
        ),
        title=UntrustedText(page[0]),
        title_since=page[1],
        text=UntrustedText(text or ""),
        readable=text is not None,
    )


def names(wanted: str) -> Callable[[Asked], Verdict]:
    """``same`` as the story whose headline holds ``wanted``."""

    def verdict(asked: Asked) -> Verdict:
        told = {story: str(asked[f"story {story} headline"]) for story in _offered(asked)}
        return Same(story_id=next(story for story, headline in told.items() if wanted in headline))

    return verdict


# --- What an answer does


async def test_a_second_source_of_the_same_news_joins_its_story(desk: Desk) -> None:
    desk.models.verdict = same
    (story,) = await desk.told(seen(), evidence())
    (joined,) = await desk.told(seen("b", read=1), evidence("b", "A title, again"))
    assert (joined.story_id, joined.headline, joined.summary) == (story.story_id, story.headline, story.summary)
    assert (joined.lead, joined.lead_item_id) == (story.lead, story.lead_item_id)
    assert [member.link for member in joined.members] == ["https://example.com/a", "https://example.com/b"]
    assert joined.version > story.version
    assert (joined.first_seen, joined.last_seen) == (NOW, NOW + timedelta(hours=1))
    (asked,) = desk.models.judged
    assert text_of(asked["title_1"]) == "A title, again"
    assert (asked[f"story {story.story_id} headline"], _offered(asked)) == ("A title", (story.story_id,))
    assert "last_story_of_this_address" not in asked


async def test_a_development_founds_a_story_that_says_what_is_new(desk: Desk) -> None:
    desk.models.verdict = development
    (story,) = await desk.told(seen(), evidence())
    (next_one,) = await desk.told(seen("b"), evidence("b", "A title, confirmed"))
    assert (next_one.follows, next_one.headline) == (story.story_id, "A title, confirmed")
    assert next_one.story_id == story_id_of(seen("b").item_id, 1, held=False)
    assert [asked.get("earlier_headline") for asked in desk.models.told] == [None, "A title"]


async def test_another_text_judged_news_founds_a_story_that_follows_the_first(desk: Desk) -> None:
    """Seen when the address said so, not when it was first seen: the feed goes by that."""
    for number, verdict in enumerate((development, new)):
        name = "ab"[number]
        desk.models.verdict = verdict
        (story,) = await desk.told(seen(name), evidence(name, f"{name} title"))
        await desk.take(seen(name, read=5))
        (second,) = await desk.take(evidence(name, f"{name} title", revision=2, text="another text"))
        assert second.follows == story.story_id
        assert second.story_id == story_id_of(seen(name).item_id, 2, held=True) != story.story_id
        assert second.first_seen == second.last_seen == NOW + timedelta(hours=5)
        assert [member.revision for member in second.members] == [2]
        held = await desk.look(lambda scope, held=story.story_id: scope.stories.get(held))  # type: ignore[misc]
        assert held is not None
        assert held.members == story.members, "what it said before stays where it was told"
        assert desk.models.judged[-1]["last_story_of_this_address"] == (story.story_id,)


async def test_another_text_of_the_same_news_is_held_and_not_told(desk: Desk) -> None:
    desk.models.verdict = same
    (story,) = await desk.told(seen(), evidence())
    assert await desk.take(evidence(revision=2, text="a text, corrected")) == []
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert (held.story_id, held.headline, held.members[0].revision) == (story.story_id, story.headline, 2)
    assert await desk.take(evidence(revision=2, text="a text, corrected")) == []
    assert len(desk.models.judged) == 1, "what is handled is not asked about again"


async def test_a_first_text_improves_the_story_its_title_made(desk: Desk) -> None:
    (story,) = await desk.told(seen(), evidence(readable=False))
    assert (story.headline, story.summary) == ("A title", ())
    (better,) = await desk.take(evidence(revision=2, title="A title"))
    assert (better.story_id, better.summary, better.lead.readable) == (story.story_id, ("About A title",), True)
    assert (better.members[0].revision, better.members[0].readable) == (2, True)
    assert desk.models.judged == [], "nobody is asked whether it is news"
    assert desk.models.embedded[-1] == "A title\ntext", "the story means what its text says"


async def test_a_first_text_of_a_member_that_does_not_lead_changes_no_words(desk: Desk) -> None:
    desk.models.verdict = same
    (story, _) = await desk.told(seen(), evidence(), seen("b"), evidence("b", readable=False))
    asked = len(desk.models.told)
    assert await desk.take(evidence("b", revision=2)) == []
    held = await desk.story_of(seen("b").item_id)
    assert held is not None
    assert [(member.revision, member.readable) for member in held.members] == [(1, True), (2, True)]
    assert (held.summary, len(desk.models.told)) == (story.summary, asked)


async def test_a_first_text_with_an_edited_title_still_gives_the_summary(desk: Desk) -> None:
    desk.models.verdict = same
    (story,) = await desk.told(seen(), said(("", 1), ("A tool is out", 1), text=None))
    assert (story.headline, story.summary) == ("A tool is out", ())
    (better,) = await desk.take(said(("", 1), ("A tool is out now", 2), revision=2))
    assert (better.story_id, better.summary) == (story.story_id, ("About A tool is out now",))
    assert len(desk.models.judged) == 1


async def test_an_item_without_a_text_is_judged_by_its_title_and_its_sources_excerpt(desk: Desk) -> None:
    first = seen().model_copy(update={"title": UntrustedText(OLD), "excerpt": UntrustedText("It fixes 304 bugs")})
    (story,) = await desk.told(first, said(("", 1), (OLD, 1), text=None))
    assert story.summary == ()
    assert desk.models.embedded == [f"{OLD}\nIt fixes 304 bugs"]
    assert text_of(desk.models.told[0]["excerpt"]) == "It fixes 304 bugs"

    renamed = {"title": UntrustedText(NEW), "excerpt": UntrustedText("It fixes 305 bugs")}
    await desk.take(seen(read=1, source="another"))
    await desk.take(seen(read=2).model_copy(update=renamed))
    await desk.take(said(("", 1), (NEW, 2), revision=2, text=None))
    assert desk.models.embedded[-1] == f"{NEW}\nIt fixes 305 bugs"
    assert text_of(desk.models.judged[-1]["excerpt"]) == "It fixes 305 bugs"


async def test_the_judge_gets_every_title_the_newest_first(desk: Desk) -> None:
    desk.models.verdict = development
    await desk.told(seen(), said((OLD, 1), (OLD, 1), ("A new Tool", 1)))
    await desk.take(said((OLD, 1), (NEW, 2), ("A new Tool", 1), revision=2))
    for asked in (desk.models.judged[-1], desk.models.told[-1]):
        assert [text_of(asked[f"title_{place}"]) for place in (1, 2, 3)] == [NEW, OLD, "A new Tool"]


async def test_what_nobody_can_see_says_nothing(desk: Desk) -> None:
    """Hidden characters neither take the place of a text nor stand for one."""
    hidden = "\u200b" * 20_000
    (story,) = await desk.told(seen(), said((hidden, 2), ("A tool", 1), revision=2, text=f"{hidden}What it does"))
    assert (story.headline, desk.models.embedded) == ("A tool", ["A tool\nWhat it does"])
    assert text_of(desk.models.told[0]["text"]) == "What it does"
    assert "title_2" not in desk.models.told[0]
    (nothing,) = await desk.told(seen("b"), said((hidden, 1), (hidden, 1), name="b", text=hidden))
    assert (nothing.headline, len(desk.models.embedded)) == ("Untitled story", 1)


async def test_an_address_that_says_nothing_founds_a_story_all_the_same(desk: Desk) -> None:
    (story,) = await desk.told(seen(), said(("", 1), ("", 1), text=None))
    assert (story.headline, desk.models.embedded, desk.models.told) == ("Untitled story", [], [])


# --- Two versions are never one story, whatever the judge answers


@pytest.mark.parametrize(
    "events",
    [
        (seen(), said((OLD, 1), (OLD, 1)), seen("b"), said((NEW, 1), (NEW, 1), name="b")),
        (seen(), said((OLD, 1), (OLD, 1)), said((OLD, 1), (NEW, 2), revision=2)),
        (seen(), said(("", 1), (OLD, 1), text=None), said((NEW, 2), (OLD, 1), revision=2)),
        (seen(), said((OLD, 1), (OLD, 1), (OLD, 1)), said((OLD, 1), ("A new Tool", 2), (NEW, 2), revision=2)),
        (seen(), said((OLD, 1), (OLD, 1), (OLD, 1)), said((OLD, 1), (f"{OLD}, a thing", 3), (NEW, 2), revision=3)),
        (seen(), said((OLD, 1), (OLD, 1)), said((f"{OLD} | Docs", 3), (NEW, 2), revision=3)),
    ],
    ids=["two-items", "renamed", "first-text", "two-sources-at-once", "another-source-later", "its-page-later"],
)
async def test_two_versions_are_two_stories(desk: Desk, events: tuple[ItemSeen | ItemEvidence, ...]) -> None:
    desk.models.verdict = same
    first, second = await desk.told(*events)
    assert second.story_id != first.story_id
    assert second.follows == first.story_id
    titles = [text_of(title) for name, title in desk.models.told[-1].items() if name.startswith("title_")]
    assert titles[0] == second.headline == NEW, "the title that tells the new version is the one it goes by"


async def test_a_new_version_no_judge_can_tell_is_headed_by_the_title_that_names_it(desk: Desk) -> None:
    (first,) = await desk.told(seen(), said((OLD, 1), (OLD, 1)))
    desk.models.fails = "refused"
    assert await desk.take(said((f"{OLD} | Docs", 3), (NEW, 2), revision=3)) == []
    (second,) = await desk.take(seen("b"))
    assert (second.follows, second.headline) == (first.story_id, NEW)


async def test_the_excerpt_is_the_one_that_came_with_the_title_that_tells_what_is_new(desk: Desk) -> None:
    """Another source has edited its title of the old version since, and has words of its own about that."""
    desk.models.verdict = same
    again, edited = f"{OLD}, a thing", "It fixes 304 bugs"
    shown = [
        seen(read=read, source=source).model_copy(
            update={"title": UntrustedText(title), "excerpt": UntrustedText(words)}
        )
        for read, source, title, words in ((1, "a-source", NEW, "It fixes 305 bugs"), (2, "source-1", again, edited))
    ]
    await desk.told(seen(), said(("", 1), (OLD, 1), (OLD, 1), text=None), *shown)
    renamed = said(("", 1), (again, 3), (NEW, 2), revision=3, text=None)
    newest_first = (called(again, 3, source="source-1"), called(NEW, 2))
    (second,) = await desk.take(renamed.model_copy(update={"source_titles": newest_first}))
    assert second.headline == NEW
    assert desk.models.embedded[-1] == f"{NEW}\nIt fixes 305 bugs"
    for asked in (desk.models.judged[-1], desk.models.told[-1]):
        assert text_of(asked["excerpt"]) == "It fixes 305 bugs"


async def _forget_vectors(database: Database) -> None:
    """As an operator does for another embedding model."""
    async with database.engine.begin() as connection:
        await connection.execute(delete(StoryVectorRow))


async def test_two_versions_are_two_stories_also_when_the_first_has_no_vector() -> None:
    renamed = said((OLD, 1), (NEW, 2), revision=2)
    first_text = said((NEW, 2), (OLD, 1), revision=2)
    for before, after in ((said((OLD, 1), (OLD, 1)), renamed), (said(("", 1), (OLD, 1), text=None), first_text)):
        async with migrated() as database:
            desk = Desk(scopes(database))
            desk.models.verdict = same
            (first,) = await desk.told(seen(), before)
            await _forget_vectors(database)
            (second,) = await desk.take(after)
            assert (second.follows, second.headline) == (first.story_id, NEW)


async def test_two_versions_are_two_stories_also_when_the_first_had_no_judge(desk: Desk) -> None:
    desk.models.verdict, desk.models.fails = same, "refused"
    assert await desk.told(seen(), said((OLD, 1), (OLD, 1))) == []
    (first,) = await desk.take(seen("b"))
    assert await desk.look(lambda scope: scope.index.get(first.story_id)) is None
    desk.models.fails = None
    (second,) = await desk.take(said((OLD, 1), (NEW, 2), revision=2))
    assert (second.follows, second.headline) == (first.story_id, NEW)


async def test_only_the_text_a_story_is_told_by_says_what_it_means() -> None:
    async with migrated() as database:
        desk = Desk(scopes(database))
        desk.models.verdict = same
        (story, _) = await desk.told(seen(), evidence(), seen("b"), evidence("b"))
        await _forget_vectors(database)
        for name, vector in (("b", False), ("a", True)):
            await desk.take(evidence(name, revision=2, text="a text, corrected"))
            held = await desk.look(lambda scope: scope.index.get(story.story_id))
            assert (held is not None) is vector


async def test_a_title_about_two_versions_does_not_open_a_story_to_the_second(desk: Desk) -> None:
    desk.models.verdict = same
    first, both, second = await desk.told(
        *(seen(), said((OLD, 1), (OLD, 1))),
        *(seen("b"), said((f"{OLD} and 1.2.305", 1), name="b")),
        *(seen("c"), said((NEW, 1), name="c")),
    )
    assert both.story_id == first.story_id
    assert (second.follows, len(second.members)) == (first.story_id, 1)


async def test_a_new_version_at_one_address_is_told_once(desk: Desk) -> None:
    """Renamed by its source; then a typo is corrected; then its page takes the new title too."""
    desk.models.verdict = same
    stories = await desk.told(
        seen(),
        said((OLD, 1), (OLD, 1)),
        said((OLD, 1), (NEW, 2), revision=2),
        said((OLD, 1), (NEW, 2), revision=3, text="a text"),
        said((NEW, 4), (NEW, 2), revision=4, text="a text"),
    )
    assert [story.headline for story in stories] == [OLD, NEW]


async def test_an_item_whose_titles_disagree_from_the_start_is_one_story(desk: Desk) -> None:
    desk.models.verdict = same
    edits = [said((OLD, 1), (NEW, 1), revision=revision, text=f"text {revision}") for revision in range(1, 5)]
    assert len(await desk.told(seen(), *edits)) == 1


async def test_an_address_joins_the_story_that_has_told_its_new_version(desk: Desk) -> None:
    desk.models.verdict = same
    first, second = await desk.told(seen(), said((OLD, 1), (OLD, 1)), seen("b"), said((NEW, 1), (NEW, 1), name="b"))
    desk.models.verdict = names("1.2.305")
    (joined,) = await desk.take(said((OLD, 1), (NEW, 2), revision=2))
    assert (joined.story_id, len(joined.members)) == (second.story_id, 2)
    assert first.story_id in _offered(desk.models.judged[-1]), "the story that holds the address is always offered"


@pytest.mark.parametrize(
    "events",
    [
        (said(("Firefox 145", 1), ("Firefox 145", 1)), said(("Firefox 145", 1), ("Firefox 146", 2), revision=2)),
        (
            said(("", 1), ("Firefox 145", 1), text=None),
            said(("", 1), ("Firefox 146", 2), revision=2),
        ),
    ],
    ids=["renamed", "with-its-first-text"],
)
async def test_what_may_be_a_version_is_asked_of_the_judge(
    desk: Desk, events: tuple[ItemEvidence, ItemEvidence]
) -> None:
    desk.models.verdict = development
    first, second = await desk.told(seen(), *events)
    assert (second.follows, second.headline) == (first.story_id, "Firefox 146")
    assert len(desk.models.judged) == 1


# --- Failures, and what waits


@pytest.mark.parametrize("fails", ["unavailable", "unanswered"])
async def test_an_outage_of_the_model_loses_nothing(desk: Desk, fails: ModelError) -> None:
    waiting = [f"w{number}" for number in range(30)]
    await desk.told(seen("before"), evidence("before", "before it"))
    desk.models.fails = fails
    for name in waiting:
        assert await desk.told(seen(name), evidence(name, f"{name} title")) == []
    (parked, *_) = [await desk.waiting()]
    assert parked is not None
    assert (parked.reason, parked.attempts) == (f"model-{fails}", 0), "tried far more often than the bound allows"

    desk.models.fails = None
    for read in range(1, len(waiting) + 1):
        told = await desk.take(seen("w0", read=read))
        assert len(told) == 1, "one event, one item"
    stories = [await desk.story_of(seen(name).item_id) for name in waiting]
    assert len({story.story_id for story in stories if story}) == len(waiting)
    assert await desk.waiting() is None


async def test_an_item_that_alone_gets_no_answer_is_told_by_its_title(desk: Desk) -> None:
    """Its text keeps the model busy past the time limit, and everybody else's is answered."""
    desk.models.fails, desk.models.fails_at = "unanswered", "endless"
    assert await desk.told(seen(), evidence(title="A long one | Site", text="endless")) == []

    def calls() -> int:
        return sum("endless" in text for text in desk.models.embedded)

    for read in range(1, 4):
        assert await desk.take(seen("idle", read=read)) == []
    parked = await desk.waiting()
    assert parked is not None
    assert (parked.reason, parked.attempts) == ("model-unanswered", 0), "nobody else has asked: it can be an outage"

    told: list[StoryChanged] = []
    for number in range(MAX_ATTEMPTS):
        name = f"healthy{number}"
        told += await desk.told(seen(name), evidence(name, f"{name} title"))
    told += await desk.take(seen("idle", read=4))
    (story,) = [story for story in told if story.lead_item_id == seen().item_id]
    assert (story.headline, story.summary) == ("A long one", ())
    spent = calls()
    await desk.take(seen("idle", read=5))
    assert (calls(), await desk.waiting()) == (spent, None), "and never asked about again"


async def test_an_endpoint_that_says_it_is_busy_uses_up_no_attempt(desk: Desk) -> None:
    """With a limit on requests some are answered and some are not, whatever they hold."""
    desk.models.fails, desk.models.fails_at = "unavailable", "endless"
    await desk.told(seen(), evidence(text="endless"))
    for number in range(2 * MAX_ATTEMPTS):
        await desk.told(seen(f"n{number}"), evidence(f"n{number}", f"n{number} title"))
    parked = await desk.waiting()
    assert parked is not None
    assert (parked.subject, parked.attempts) == (seen().item_id, 0)


async def test_another_text_that_came_in_an_outage_is_judged_after_it(desk: Desk) -> None:
    (story,) = await desk.told(seen(), evidence())
    desk.models.fails = "unavailable"
    assert await desk.take(evidence(title=NEW, revision=2)) == []
    desk.models.fails, desk.models.verdict = None, development
    (second,) = await desk.take(seen("b"))
    assert (second.follows, second.lead_item_id) == (story.story_id, seen().item_id)
    assert await desk.waiting() is None


@pytest.mark.parametrize("fails", ["malformed", "refused"])
async def test_an_item_no_judge_can_answer_for_is_told_by_its_title(desk: Desk, fails: ModelError) -> None:
    desk.models.fails = fails
    await desk.take(seen())
    assert await desk.take(evidence(title="Example.com asks @someone | Site")) == []
    parked = await desk.waiting()
    assert parked is not None
    assert (parked.subject, parked.reason, parked.attempts) == (seen().item_id, f"model-{fails}", 1)
    (story,) = await desk.take(seen("b"))
    assert (story.lead_item_id, story.headline, story.summary) == (seen().item_id, "Example com asks someone", ())
    assert await desk.waiting() is None


async def test_a_judge_that_names_a_story_it_was_not_offered_has_not_answered(desk: Desk) -> None:
    elsewhere = story_id_of(seen("x").item_id, 1, held=False)
    (first,) = await desk.told(seen(), evidence())
    desk.models.verdict = lambda asked: Same(story_id=elsewhere)
    assert await desk.told(seen("b"), evidence("b")) == []
    parked = await desk.waiting()
    assert parked is not None
    assert (parked.reason, parked.attempts) == ("not-offered", 1)
    (story,) = await desk.take(seen("c"))
    assert (story.lead_item_id, story.follows) == (seen("b").item_id, None)
    desk.models.verdict = same
    (joined,) = await desk.told(seen("d"), evidence("d"))
    assert joined.story_id in {first.story_id, story.story_id}


async def test_a_first_text_no_judge_can_word_leaves_its_story_the_words_it_has(desk: Desk) -> None:
    (story,) = await desk.told(seen(), evidence(readable=False))
    desk.models.fails = "malformed"
    assert await desk.take(evidence(title="Another title", revision=2)) == []
    (better,) = await desk.take(seen("b"))
    assert (better.story_id, better.headline, better.lead.readable) == (story.story_id, story.headline, True)


async def test_newer_evidence_places_a_waiting_item(desk: Desk) -> None:
    desk.models.fails = "unavailable"
    await desk.told(seen(), evidence())
    desk.models.fails = None
    (story,) = await desk.take(evidence(title="A better title", revision=2))
    assert (story.headline, story.members[0].revision) == ("A better title", 2)
    assert await desk.waiting() is None


async def test_waiting_work_of_an_item_that_has_its_story_is_dropped(desk: Desk) -> None:
    await desk.told(seen(), evidence())
    await desk.look(lambda scope: scope.waiting.park(seen().item_id, "model-unavailable", ANY_ITEM_EVENT))
    assert await desk.take(seen("b")) == []
    assert await desk.waiting() is None


# --- Several events at once


async def test_two_items_joining_one_story_at_once_are_both_its_members(desk: Desk) -> None:
    desk.models.verdict = same
    (story,) = await desk.told(seen(), evidence(), seen("b"), seen("c"))
    desk.models.meet = asyncio.Barrier(2)
    await asyncio.gather(desk.take(evidence("b")), desk.take(evidence("c")))
    held = await desk.story_of(seen("c").item_id)
    assert held is not None
    assert held.story_id == story.story_id
    assert {member.item_id for member in held.members} == {seen(name).item_id for name in "abc"}


async def test_the_same_news_twice_at_once_is_one_story(desk: Desk) -> None:
    """Neither finds the other when it is judged; the second to be placed does, and is judged again."""
    desk.models.verdict = same
    await desk.told(seen(), seen("b"))
    desk.models.meet = asyncio.Barrier(2)
    replies = await asyncio.gather(desk.take(evidence()), desk.take(evidence("b")))
    assert len({story.story_id for reply in replies for story in reply}) == 1
    held = await desk.story_of(seen().item_id)
    assert held is not None
    assert len(held.members) == 2


async def test_two_versions_joining_one_story_at_once_are_not_both_in_it(desk: Desk) -> None:
    """It names no version when they are judged, so neither is told apart from it yet."""
    desk.models.verdict = same
    (story,) = await desk.told(seen(), evidence(title="Tool is out"), seen("b"), seen("c"))
    desk.models.meet = asyncio.Barrier(2)
    await asyncio.gather(desk.take(evidence("b", OLD)), desk.take(evidence("c", NEW)))
    stories = [await desk.story_of(seen(name).item_id) for name in "bc"]
    assert sorted(held.follows == story.story_id for held in stories if held) == [False, True]
    assert sorted(held.story_id == story.story_id for held in stories if held) == [False, True]


async def test_different_items_at_once_are_judged_once_each(desk: Desk) -> None:
    """What is placed elsewhere in the index disturbs nobody."""
    items = [f"n{number}" for number in range(25)]
    for name in items:
        await desk.take(seen(name))
    replies = await asyncio.gather(*(desk.take(evidence(name, f"{name} title")) for name in items))
    assert [len(reply) for reply in replies] == [1] * len(items)
    assert len(desk.models.embedded) == len(desk.models.told) == len(items)


async def test_two_waiting_items_resumed_at_once_are_each_placed_once(desk: Desk) -> None:
    desk.models.fails = "unavailable"
    await desk.told(seen("a"), evidence("a", "a title"), seen("b"), evidence("b", "b title"))
    desk.models.fails = None
    desk.models.meet = asyncio.Barrier(2)
    replies = await asyncio.gather(desk.take(seen("c")), desk.take(seen("d")))
    assert [len(reply) for reply in replies] == [1, 1]
    assert {reply[0].lead_item_id for reply in replies} == {seen("a").item_id, seen("b").item_id}
    assert await desk.waiting() is None


async def test_waiting_items_resumed_by_each_others_events_are_placed_once(desk: Desk) -> None:
    items = ("a", "b", "c", "d")
    desk.models.fails = "unavailable"
    for name in items:
        await desk.told(seen(name), evidence(name, f"{name} title"))
    desk.models.fails = None
    replies = await asyncio.gather(*(desk.take(seen(name, read=1)) for name in items))
    told = [story for reply in replies for story in reply]
    stories = [await desk.story_of(seen(name).item_id) for name in items]
    assert len({story.story_id for story in told}) == len(told) == len(items)
    assert [story.last_seen for story in stories if story] == [NOW + timedelta(hours=1)] * len(items)


async def test_members_of_one_story_seen_again_at_once_all_count(desk: Desk) -> None:
    desk.models.verdict = same
    items = [f"m{number}" for number in range(10)]
    for name in items:
        await desk.told(seen(name), evidence(name))
    await asyncio.gather(*(desk.take(seen(name, read=read)) for read, name in enumerate(items, start=1)))
    held = await desk.story_of(seen("m0").item_id)
    assert held is not None
    assert (len(held.members), held.last_seen) == (10, NOW + timedelta(hours=10))


async def test_the_signals_are_read_from_the_database() -> None:
    def shown(sample: str) -> float:
        value = REGISTRY.get_sample_value(sample)
        assert value is not None
        return value

    without, newest = "story_desk_items_without_story", "story_desk_newest_story_timestamp_seconds"
    async with migrated() as database:
        metrics, desk = StoryDeskMetrics(database), Desk(scopes(database))
        await desk.take(seen())
        await desk.take(seen("b"))
        just_now = datetime.now(UTC)  # noqa: TID251 - the database's own clock judges what is late
        await desk.take(seen("c").model_copy(update={"sighted_at": just_now}))
        await metrics.refresh()
        assert (shown(without), shown(newest)) == (2, 0), "the one seen just now is not late"
        await desk.take(evidence())
        await metrics.refresh()
        assert shown(without) == 1
        assert abs(shown(newest) - just_now.timestamp()) < 600


# --- What is stored


async def test_nul_characters_are_held_without(desk: Desk) -> None:
    """No text and no JSON of Postgres takes one; an event that brought one would come again for ever."""
    await desk.take(seen().model_copy(update={"title": UntrustedText("As\x00 listed")}))
    (story,) = await desk.take(said(("", 1), ("As\x00 listed", 1), text="be\x00fore"))
    assert story.headline == "As listed"
    ready = await desk.look(
        lambda scope: scope.held.ready(seen().item_id, arriving=said(("x", 2), ("As listed", 1), revision=2))
    )
    assert ready is not None
    assert ready.excerpt is not None, "a title still finds the sighting it came with"


async def test_every_record_names_the_event_that_wrote_it() -> None:
    async with migrated() as database:
        desk = Desk(scopes(database))
        await desk.take(seen())
        placed, moved = EventId(desk.clock.new_id()), EventId(desk.clock.new_id())
        await desk.receive(evidence(), placed)
        await desk.receive(seen(read=1), moved)
        async with database.sessions() as session:
            story = (await session.scalars(select(StoryRow))).one()
            member = (await session.scalars(select(MemberRow))).one()
            held = (await session.scalars(select(HeldEvidenceRow))).one()
    by, then = f"story-desk/event:{placed}", f"story-desk/event:{moved}"
    assert (story.created_by, story.updated_by) == (by, then)
    assert (member.created_by, member.updated_by) == (by, by)
    assert (held.created_by, held.updated_by) == (by, by)


async def test_stored_values_that_are_refused_stop_nothing() -> None:
    """A release made the checks stricter: the story and the waiting item they are in stand still, every event is
    handled, and the waiting item ends lost and counted."""
    async with migrated() as database:
        desk = Desk(scopes(database))
        await desk.told(seen("told"), evidence("told"))
        desk.models.fails = "unavailable"
        await desk.told(seen("waits"), evidence("waits"))
        desk.models.fails = None
        async with database.engine.begin() as connection:
            await connection.execute(update(StoryRow).values(headline="<b>no longer allowed</b>"))
            await connection.execute(update(HeldSightingRow).values(link="http://example.com/no-longer-allowed"))

        assert await desk.take(seen("told", read=1)) == []
        for read in range(2, 2 + MAX_ATTEMPTS):
            assert await desk.take(seen("told", read=read)) == []
        waits = seen("waits").item_id
        assert await desk.look(lambda scope: scope.waiting.park(waits, "x", ANY_ITEM_EVENT)) == "lost"
