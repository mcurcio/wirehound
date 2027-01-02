"""Async tests run on asyncio, the loop the services run on; and the desk every test of Story desk builds the same way:
Postgres as the service's own revisions make it, the real intake and handlers, and a model that answers as a test tells
it. What is near, and who wins of two events at once, is decided in SQL: no fake repeats it."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Final, cast

import pytest
from pydantic import BaseModel, SecretStr

import story_desk
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import EventId, Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle, StoryChanged, Tick
from contracts.internal.fetch import PreviewRefusal
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake
from models.port import JudgeDatum, JudgeTask, ModelError, PromptRef, Vector
from persistence.ports import Actor, CommandCause
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.memory import ManualClock
from persistence.testing.postgres import fresh_database
from primitives.result import Err, Ok, Result
from sameness import files
from sameness.judge import SamenessJudge
from sameness.place import NewAnswer, PlaceAnswer, SameAnswer
from sameness.version import ExampleSet, Guide, JudgeVersion
from story_desk.adapters.finder import FinderSettings
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.vectors import CachedReadingVectors
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler, TickHandler
from story_desk.app.placing import Placing
from story_desk.app.versions import take_up
from story_desk.app.words import WordsJudge
from story_desk.domain.headline import HeadlineAnswer
from story_desk.domain.pace import Pace
from story_desk.domain.story import Story
from story_desk.ports import StoryDeskScope

NOW: Final = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
TOKEN: Final = token_urlsafe(24)
OPERATOR: Final = Actor("story-desk", CommandCause("look"))
FINDER: Final = FinderSettings(embed_model="embed-1", limit=5, max_distance=0.35)
OLDEST_TICK: Final = timedelta(minutes=5)
EVERY_MINUTE: Final = Pace(old_after=timedelta(days=1), old_every=1)
VERSION: Final = JudgeVersion(Guide("Same event, same news."), ExampleSet(()))
MIGRATIONS: Final = Path(story_desk.__file__).parent / "migrations"

type Units = SqlUnitOfWork[SqlStoryDeskScope]
type Answer = SameAnswer | NewAnswer
type Verdict = Callable[[dict[str, JudgeDatum]], Answer]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def plain(datum: object) -> object:
    """A prompt's data as the model reads it: JSON, texts as strings."""
    return json.loads(json.dumps(datum, default=lambda each: getattr(each, "untrusted_str", each.__str__)()))


def first_word(datum: object) -> str:
    report = cast("dict[str, list[str]]", plain(datum))
    return (report["titles"] or [""])[0].split(" ")[0].lower()


def by_first_word(asked: dict[str, JudgeDatum]) -> Answer:
    """The same story as the first candidate whose lead starts with the report's first word; else a new one."""
    word = first_word(asked["report"])
    for story in cast("list[dict[str, str]]", plain(asked["candidates"])):
        if first_word(story["lead"]) == word:
            return SameAnswer.model_validate({"verdict": "same", "story_id": story["id"], "subjects": ()})
    return founds()


def founds(follows: StoryId | None = None) -> NewAnswer:
    return NewAnswer(
        verdict="new",
        subjects=(),
        happening=UntrustedText("Something happened"),
        occurrence=None,
        happened_at=None,
        follows=follows,
    )


@dataclass
class Models:
    """The model port. Two texts lie together when their first words do; the verdict is the test's, and a headline is
    the title it is told to go by."""

    verdict: Verdict = by_first_word
    fails: ModelError | None = None
    embedded: list[str] = field(default_factory=list)
    placed: list[JudgeTask[BaseModel]] = field(default_factory=list)
    told: list[dict[str, JudgeDatum]] = field(default_factory=list)
    told_about: list[dict[str, str]] = field(default_factory=list)
    _axes: dict[str, int] = field(default_factory=dict)

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        if self.fails:
            return Err(self.fails)
        self.embedded += (said := [text.untrusted_str() for text in texts])
        return Ok(tuple(self._vector(text) for text in said))

    def _vector(self, text: str) -> Vector:
        axis = self._axes.setdefault(text.split()[0].lower(), len(self._axes))
        return tuple(float(place == axis) for place in range(64))

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        if self.fails:
            return Err(self.fails)
        answer: BaseModel
        if task.answer is PlaceAnswer:
            self.placed.append(cast("JudgeTask[BaseModel]", task))
            answer = PlaceAnswer(answer=self.verdict(dict(task.data)))
        else:
            self.told.append(dict(task.data))
            self.told_about.append(dict(task.about))
            title = cast("UntrustedText", task.data["title_1"]).untrusted_str().split(" | ")[0]
            said = () if "text" not in task.data else (UntrustedText(f"About {title}"),)
            answer = HeadlineAnswer(headline=UntrustedText(title), opening=said, key_points=())
        return Ok(cast("A", answer))


def placing(
    models: Models,
    units: Units,
    clock: ManualClock,
    *,
    version: JudgeVersion = VERSION,
    seconds: float = 30.0,
    join_distance: float | None = None,
) -> Placing:
    return Placing(
        judge=SamenessJudge(models=models, mechanics=files.mechanics(), judge_model="judge-1"),
        words=WordsJudge(models=models, prompt=PromptRef("headline", "1", "What happened?")),
        vectors=CachedReadingVectors(models=models, units=units, embed_model=FINDER.embed_model),
        version=version,
        units=units,
        clock=clock,
        example_limit=4,
        seconds=seconds,
        join_distance=join_distance,
    )


def scopes(database: Database, max_attempts: int = 2) -> Units:
    return SqlUnitOfWork[SqlStoryDeskScope](
        database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=max_attempts, finder=FINDER)
    )


@asynccontextmanager
async def migrated() -> AsyncIterator[Database]:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        yield database
        await database.dispose()


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    async with migrated() as database:
        yield database


@pytest.fixture
async def units(database: Database) -> Units:
    units = scopes(database)
    await take_up(units, VERSION)
    return units


class Desk:
    """The service over one database, given events as the hop would."""

    def __init__(
        self,
        units: Units,
        models: Models | None = None,
        *,
        version: JudgeVersion = VERSION,
        seconds: float = 30.0,
        join_distance: float | None = None,
        pace: Pace = EVERY_MINUTE,
    ) -> None:
        """``version`` is taken up already."""
        self.units = units
        self.models = models or Models()
        self.clock = ManualClock(NOW)
        self.placing = placing(
            self.models, units, self.clock, version=version, seconds=seconds, join_distance=join_distance
        )
        emitter = Emitter("story-desk", self.clock)
        self._intake = Intake[StoryDeskScope](
            service="story-desk",
            token=SecretStr(TOKEN),
            routes=[
                Route(ItemSeen, ItemSeenHandler(self.clock)),
                Route(ItemEvidence, ItemEvidenceHandler()),
                Route(Tick, TickHandler(self.placing, units, emitter, self.clock, oldest_tick=OLDEST_TICK, pace=pace)),
            ],
            unit_of_work=units,
            clock=self.clock,
        )

    async def take(self, payload: ItemSeen | ItemEvidence) -> list[StoryChanged]:
        """The event, then a tick: the stories the tick changed."""
        assert await self.deliver(payload) == [], "an item event only stores"
        return await self.tick()

    async def tick(self, *, late: timedelta = timedelta()) -> list[StoryChanged]:
        """A tick that comes ``late``."""
        return await self.deliver(Tick(slot=self.clock.now() - late))

    async def deliver(
        self, payload: ItemSeen | ItemEvidence | Tick, event_id: EventId | None = None
    ) -> list[StoryChanged]:
        """The stories the event changed, as the next service decodes them."""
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
        emitted = json.loads(body)["emit"]
        assert all(event["topic"] == "stories" for event in emitted)
        return [StoryChanged.model_validate(event["envelope"]["data"]) for event in emitted]

    async def told(self, *payloads: ItemSeen | ItemEvidence) -> list[StoryChanged]:
        return [story for payload in payloads for story in await self.take(payload)]

    async def look[T](self, at: Callable[[SqlStoryDeskScope], Awaitable[T]]) -> T:
        return await self.units.run(OPERATOR, at)

    async def story_of(self, item_id: ItemId) -> Story | None:
        async def at(scope: SqlStoryDeskScope) -> Story | None:
            story_id = await scope.stories.story_of_item(item_id)
            return None if story_id is None else await scope.stories.get(story_id)

        return await self.look(at)


@pytest.fixture
def desk(units: Units) -> Desk:
    return Desk(units)


def seen(name: str = "a", *, read: int = 0, source: str = "a-source", title: str | None = None) -> ItemSeen:
    link = check_link(f"https://example.com/{name}")
    assert isinstance(link, Ok)
    at = NOW + timedelta(hours=read)
    return ItemSeen(
        item_id=ItemId(sha256(link.value.encode()).hexdigest()),
        read_id=ReadId(f"{source}@{at:%Y-%m-%dT%H:%MZ}"),
        link=link.value,
        source_id=SourceId(source),
        publisher=Host("example.com"),
        title=UntrustedText(title or f"{name} as listed"),
        excerpt=UntrustedText("what the source says"),
        sighted_at=at,
    )


def picture(name: str) -> CheckedLink:
    link = check_link(f"https://example.com/pictures/{name}.jpg")
    assert isinstance(link, Ok)
    return link.value


def evidence(
    name: str = "a",
    title: str = "A title | Site",
    *,
    revision: int = 1,
    text: str = "text",
    readable: bool = True,
    image: str | None = None,
    refuses: tuple[PreviewRefusal, ...] = (),
) -> ItemEvidence:
    """``image``: the name of its picture."""
    return ItemEvidence(
        item_id=seen(name).item_id,
        revision=revision,
        source_titles=(SourceTitle(source_id=SourceId("a-source"), title=UntrustedText(title), since=revision),),
        title=UntrustedText(title if readable else ""),
        title_since=revision,
        text=UntrustedText(text if readable else ""),
        readable=readable,
        image=None if image is None else picture(image),
        refuses=refuses,
    )


class Kit:
    """What a test builds its desk and items from, handed out by the ``kit`` fixture (a test module cannot import this
    one; its types are imported for checking only)."""

    now = NOW
    finder = FINDER
    version = VERSION
    operator = OPERATOR
    Models = Models
    Desk = Desk
    seen = staticmethod(seen)
    evidence = staticmethod(evidence)
    picture = staticmethod(picture)
    founds = staticmethod(founds)
    first_word = staticmethod(first_word)
    plain = staticmethod(plain)
    scopes = staticmethod(scopes)
    placing = staticmethod(placing)
    migrated = staticmethod(migrated)


@pytest.fixture
def kit() -> Kit:
    return Kit()
