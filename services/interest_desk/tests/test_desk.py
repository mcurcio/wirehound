"""The Interest desk against its page's green criteria (docs/slices/IN1-interest-desk.md), in memory and on Postgres:
the real handlers and author, a model that embeds by keywords and answers a borderline call as a test tells it."""

from base64 import b64encode
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Any, Final, cast
from uuid import UUID

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy import create_engine

import interest_desk
from checked_line.line import CheckedLine, check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import ConsumerName, EventId, Host, ItemId, SourceId, StoryId
from contracts.internal.events import Member, StoryChanged, StoryGone, StoryJudged, Tick
from contracts.protocol import Envelope, EventPayload
from contracts.published import (
    CitedLine,
    Feedback,
    Interest,
    Lead,
    Mute,
    Profile,
    ProfileDraft,
    ProfileWritten,
    PublisherLean,
    Summary,
)
from events.emitter import Emitter
from events.handler import Applied, EventHandler, Stale
from interest_desk.adapters import routes
from interest_desk.adapters.repositories import SqlInterestDeskScope
from interest_desk.adapters.tables import InterestDeskBase
from interest_desk.app.author import Author, Conflict
from interest_desk.app.handlers import StoryChangedHandler, StoryGoneHandler, TickHandler
from interest_desk.app.judging import BorderlineAnswer, Judging
from interest_desk.domain.story import MAX_ATTEMPTS, HeldStory
from interest_desk.ports import InterestDeskScope
from logins import ConfiguredLogins, Credential
from models.port import JudgeTask, ModelError, PromptRef, Vector
from persistence.ports import Actor, CommandCause, EventCause, StoredReplies, UnitOfWork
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
from primitives.result import Err, Ok, Result

NOW: Final = datetime(2026, 12, 21, 12, tzinfo=UTC)
MIGRATIONS: Final = Path(interest_desk.__file__).parent / "migrations"
LOOK: Final = Actor("interest-desk", CommandCause("look"))
AUTHOR: Final = ConsumerName("hermes")
pytestmark = pytest.mark.anyio

PROMPT: Final = PromptRef(name="borderline", version="1", text="Decide.")

TOPICS: Final = ("robot", "rocket", "football", "election", "cooking")
"""The embedding's dimensions: a text lies along each topic word it holds."""


def line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


# --- Memory repositories, shaped as the SQL ones


PROFILES: Final = Table[int, Profile]("profiles")
FEEDBACK: Final = Table[int, Feedback]("feedback")
STORIES: Final = Table[StoryId, HeldStory]("stories")


class MemoryProfiles:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._rows = transaction.rows(PROFILES)

    async def current(self) -> Profile | None:
        held = [row.row for _, row in self._rows.items()]
        return max(held, key=lambda profile: profile.version, default=None)

    async def add(self, profile: Profile) -> None:
        self._rows.insert(profile.version, profile)


class MemoryFeedback:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._rows = transaction.rows(FEEDBACK)

    async def add(self, feedback: Feedback) -> None:
        self._rows.insert(len(list(self._rows.items())) + 1, feedback)

    async def since(self, said_at: datetime, limit: int) -> Sequence[Feedback]:
        said = sorted((row.row for _, row in self._rows.items()), key=lambda each: each.said_at)
        return tuple(each for each in said if each.said_at >= said_at)[:limit]


class MemoryStories:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self._rows = transaction.rows(STORIES)

    async def get(self, story_id: StoryId) -> HeldStory | None:
        return self._rows.get(story_id)

    async def save(self, story: HeldStory) -> None:
        self._rows.put(story.story_id, story)

    async def due(self, limit: int, *, profile_version: int, told_since: datetime) -> Sequence[HeldStory]:
        def owed(story: HeldStory) -> bool:
            other = story.verdict is None or story.verdict.profile_version != profile_version
            return story.due or (story.told_at >= told_since and story.attempts < MAX_ATTEMPTS and other)

        held = [row.row for _, row in self._rows.items() if row.row.state == "told" and owed(row.row)]
        return sorted(held, key=lambda story: story.told_at, reverse=True)[:limit]


@dataclass(frozen=True, slots=True)
class MemoryScope:
    replies: StoredReplies
    profiles: MemoryProfiles
    feedback: MemoryFeedback
    stories: MemoryStories


def memory_scope(transaction: MemoryTransaction) -> InterestDeskScope:
    return MemoryScope(
        InMemoryStoredReplies(transaction),
        MemoryProfiles(transaction),
        MemoryFeedback(transaction),
        MemoryStories(transaction),
    )


@asynccontextmanager
async def in_memory() -> AsyncIterator[UnitOfWork[InterestDeskScope]]:
    yield InMemoryUnitOfWork(MemoryDatabase(ManualClock(NOW)), memory_scope)


@asynccontextmanager
async def on_postgres() -> AsyncIterator[UnitOfWork[InterestDeskScope]]:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        yield SqlUnitOfWork[InterestDeskScope](database, SqlInterestDeskScope)
        await database.dispose()


@pytest.fixture(params=[in_memory, on_postgres], ids=["memory", "postgres"])
async def units(request: pytest.FixtureRequest) -> AsyncIterator[UnitOfWork[InterestDeskScope]]:
    param: Any = request.param
    async with param() as made:
        yield made


# --- The model


@dataclass
class Models:
    """Embeds a text along :data:`TOPICS`; answers a borderline call with ``decision`` (``None``: refuses)."""

    decision: str | None = "keep"
    interest: str | None = None
    fails: ModelError | None = None
    embedded: list[str] = field(default_factory=list)
    asked: list[JudgeTask[BaseModel]] = field(default_factory=list)

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        if self.fails:
            return Err(self.fails)
        said = [text.untrusted_str().lower() for text in texts]
        self.embedded += said
        return Ok(tuple(tuple(1.0 if topic in text else 0.0 for topic in TOPICS) for text in said))

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        self.asked.append(cast("JudgeTask[BaseModel]", task))
        if self.decision is None:
            return Err("malformed")
        answer = BorderlineAnswer(
            decision=UntrustedText(self.decision),
            interest=None if self.interest is None else UntrustedText(self.interest),
        )
        return Ok(cast("A", answer))


# --- The desk


@dataclass
class Desk:
    units: UnitOfWork[InterestDeskScope]
    models: Models
    clock: ManualClock
    told: list[StoryJudged] = field(default_factory=list)
    events: int = 0

    def __post_init__(self) -> None:
        judging = Judging(models=self.models, prompt=PROMPT)
        emitter = Emitter("interest-desk", self.clock)
        self.changed = StoryChangedHandler(judging, self.units, emitter, self.clock)
        self.gone = StoryGoneHandler(emitter, self.clock)
        self.tick = TickHandler(judging, self.units, emitter, self.clock)
        self.author = Author(self.units)

    async def deliver[D: EventPayload, P](
        self, handler: EventHandler[D, P, InterestDeskScope], payload: D
    ) -> list[StoryJudged]:
        """As the intake runs it: prepare, then apply under the subject lock, again while ``Stale``."""
        self.events += 1
        event = Envelope[D](
            id=EventId(UUID(int=self.events)),
            source="story-desk",
            type=payload.event_type,
            subject=payload.subject(),
            time=self.clock.now(),
            data=payload,
        )
        for attempt in range(5):
            prepared = await handler.prepare(event, attempt)

            async def apply(scope: InterestDeskScope, prepared: P = prepared) -> Applied | Stale:
                return await handler.apply(event, prepared, scope)

            done = await self.units.run(Actor("interest-desk", EventCause(event.id)), apply, subject=payload.subject())
            if isinstance(done, Applied):
                judged = [cast("StoryJudged", each.envelope.data) for each in done.emit]
                self.told += judged
                return judged
            assert isinstance(done, Stale)
        raise AssertionError("stale five times")

    async def story(self, story: StoryChanged) -> list[StoryJudged]:
        return await self.deliver(self.changed, story)

    async def ticks(self) -> list[StoryJudged]:
        return await self.deliver(self.tick, Tick(slot=self.clock.now()))

    async def profile(self, draft: ProfileDraft, *, dry_run: bool = False) -> ProfileWritten | Conflict:
        return await self.author.write(AUTHOR, draft, dry_run=dry_run)

    async def held(self, number: int) -> HeldStory | None:
        return await self.units.run(LOOK, lambda scope: scope.stories.get(story_id(number)))


@pytest.fixture
async def desk(units: UnitOfWork[InterestDeskScope]) -> Desk:
    return Desk(units, Models(), ManualClock(NOW))


def story_id(number: int) -> StoryId:
    return StoryId(UUID(f"01890000-0000-7000-8000-{number:012}"))


def changed(
    number: int,
    headline: str,
    *,
    version: int = 1,
    revision: int | None = None,
    hours: float = 0,
    publisher: str = "example.com",
) -> StoryChanged:
    link = check_link(f"https://{publisher}/{number}")
    assert isinstance(link, Ok)
    item, host = ItemId(f"{number:064x}"), Host(publisher)
    return StoryChanged(
        story_id=story_id(number),
        version=version,
        revision=version if revision is None else revision,
        told_at=NOW - timedelta(hours=hours),
        headline=line(headline),
        summary=Summary(opening=(CitedLine(line=line("What it says first")),)),
        lead=Lead(url=link.value, publisher=host, readable=True),
        lead_item_id=item,
        members=(
            Member(item_id=item, revision=1, readable=True, source_id=SourceId("s"), publisher=host, link=link.value),
        ),
        member_count=1,
        first_seen=NOW,
        last_seen=NOW,
    )


ROBOTS: Final = Interest(id="robots", label=line("Robots"), about=line("robot news"), weight=1.0)
ROCKETS: Final = Interest(id="rockets", label=line("Rockets"), about=line("rocket launches"), weight=1.0)
FOOTBALL: Final = Mute(id="football", label=line("Football"), about=line("football results"))


def draft(based_on: int | None = None, **changes: Any) -> ProfileDraft:
    return ProfileDraft.model_validate(
        {"based_on": based_on, "interests": (ROBOTS,), "keep_at": 0.5, "volume": 5, **changes}
    )


# --- Green criteria


async def test_before_any_profile_every_story_is_kept_with_no_model_call(desk: Desk) -> None:  # criterion 10
    (verdict,) = await desk.story(changed(1, "Cooking at home"))
    assert (verdict.outcome, verdict.score, verdict.profile_version, verdict.reason) == (
        "kept",
        1.0,
        0,
        "no profile yet",
    )
    assert desk.models.embedded == []


async def test_a_story_matching_an_interest_is_kept_with_it_named_and_no_judge_call(desk: Desk) -> None:  # 1
    await desk.profile(draft())
    (verdict,) = await desk.story(changed(1, "A robot walks"))
    assert (verdict.outcome, verdict.matched, verdict.reason, verdict.profile_version) == (
        "kept",
        ("robots",),
        "matches Robots",
        1,
    )
    assert verdict.score == pytest.approx(1.0)
    assert desk.models.asked == []


async def test_a_story_matching_a_mute_is_dropped_though_it_matches_an_interest(desk: Desk) -> None:  # 2
    await desk.profile(draft(mutes=(FOOTBALL,)))
    (verdict,) = await desk.story(changed(1, "A robot plays football"))
    assert (verdict.outcome, verdict.matched, verdict.reason) == ("dropped", ("football",), "muted: Football")


async def test_a_quiet_join_makes_no_new_verdict(desk: Desk) -> None:  # 3
    await desk.profile(draft())
    assert len(await desk.story(changed(1, "A robot walks", version=10))) == 1
    embedded = len(desk.models.embedded)
    assert await desk.story(changed(1, "A robot walks", version=10, revision=11)) == []
    assert len(desk.models.embedded) == embedded
    held = await desk.held(1)
    assert held is not None
    assert held.revision == 11
    (again,) = await desk.story(changed(1, "A robot runs", version=12, revision=12))
    assert again.story_version == 12


async def test_an_older_revision_changes_nothing(desk: Desk) -> None:
    await desk.story(changed(1, "A robot walks", version=10))
    assert await desk.story(changed(1, "A robot walked", version=9)) == []


async def test_a_profile_change_rejudges_stories_told_within_72_hours_only(desk: Desk) -> None:  # 4
    await desk.profile(draft())
    await desk.story(changed(1, "A rocket launches", hours=1))
    await desk.story(changed(2, "A rocket landed", hours=80))
    assert [each.outcome for each in desk.told] == ["dropped", "dropped"]
    written = await desk.profile(draft(1, interests=(ROBOTS, ROCKETS)))
    assert isinstance(written, ProfileWritten)
    (rejudged,) = await desk.ticks()
    assert (rejudged.story_id, rejudged.outcome, rejudged.profile_version) == (story_id(1), "kept", 2)
    assert rejudged.seq > desk.told[0].seq
    assert await desk.ticks() == []


async def test_put_naming_an_old_version_is_refused(desk: Desk) -> None:  # 6
    assert isinstance(await desk.profile(draft()), ProfileWritten)
    assert isinstance(await desk.profile(draft(1, keep_at=0.6)), ProfileWritten)
    assert await desk.profile(draft(1, keep_at=0.7)) == Conflict(current=2)
    assert await desk.profile(draft(None)) == Conflict(current=2)


async def test_a_dry_run_names_the_gated_changes_and_stores_nothing(desk: Desk) -> None:  # 7
    await desk.profile(draft())
    dry = await desk.profile(draft(1, mutes=(FOOTBALL,)), dry_run=True)
    assert dry == ProfileWritten(version=2, changes=("mute-added",), dry_run=True)
    assert (await desk.author.profile(AUTHOR) or draft()).mutes == ()
    real = await desk.profile(draft(1, mutes=(FOOTBALL,)))
    assert real == ProfileWritten(version=2, changes=("mute-added",), dry_run=False)


async def test_a_borderline_answer_that_is_not_keep_or_drop_keeps_the_embeddings_outcome(desk: Desk) -> None:  # 8
    await desk.profile(draft(keep_at=0.75))
    desk.models.decision = "maybe, it depends"
    (verdict,) = await desk.story(changed(1, "A robot votes in the election"))
    assert verdict.score == pytest.approx(0.7071, abs=1e-3)
    assert (verdict.outcome, verdict.reason) == ("dropped", "nothing matched closely enough")
    assert len(desk.models.asked) == 1


async def test_a_borderline_keep_names_the_interest_the_judge_matched(desk: Desk) -> None:
    await desk.profile(draft(keep_at=0.75, interests=(ROBOTS, ROCKETS)))
    desk.models.interest = "rockets"
    (verdict,) = await desk.story(changed(1, "A robot rocket"))
    assert (verdict.outcome, verdict.matched[0], verdict.reason) == ("kept", "rockets", "matches Rockets")


async def test_a_failed_borderline_call_keeps_the_embeddings_outcome(desk: Desk) -> None:
    await desk.profile(draft(keep_at=0.75))
    desk.models.decision = None
    (verdict,) = await desk.story(changed(1, "A robot votes in the election"))
    assert verdict.outcome == "dropped"


async def test_the_borderline_call_holds_the_story_and_profile_as_data(desk: Desk) -> None:
    await desk.profile(draft(keep_at=0.75, mutes=(FOOTBALL,)))
    await desk.story(changed(1, "A robot votes in the election"))
    (task,) = desk.models.asked
    assert set(task.data) == {"story", "interests", "mutes"}
    assert task.about == {"story": str(story_id(1)), "profile": "1"}


async def test_a_publisher_you_avoid_is_said_so(desk: Desk) -> None:
    await desk.profile(draft(publishers=(PublisherLean(host=Host("shouty.com"), lean="avoid"),)))
    (verdict,) = await desk.story(changed(1, "A robot rocket election cooking", publisher="shouty.com"))
    assert (verdict.outcome, verdict.reason) == ("dropped", "from a publisher you avoid")


async def test_a_gone_story_says_gone(desk: Desk) -> None:
    await desk.story(changed(1, "A robot walks", version=10))
    (verdict,) = await desk.deliver(desk.gone, StoryGone(story_id=story_id(1), revision=11))
    assert (verdict.outcome, verdict.reason, verdict.story_version) == ("gone", None, 10)
    assert verdict.seq > desk.told[0].seq
    assert await desk.story(changed(1, "A robot walks", version=10, revision=10)) == []


async def test_a_judgement_that_cannot_finish_waits_for_a_tick(desk: Desk) -> None:
    await desk.profile(draft())
    desk.models.fails = "unavailable"
    assert await desk.story(changed(1, "A robot walks")) == []
    held = await desk.held(1)
    assert held is not None
    assert (held.due, held.attempts) == (True, 1)
    desk.models.fails = None
    (verdict,) = await desk.ticks()
    assert verdict.outcome == "kept"


async def test_a_story_that_keeps_failing_is_no_longer_due(desk: Desk) -> None:
    await desk.profile(draft())
    desk.models.fails = "unavailable"
    await desk.story(changed(1, "A robot walks"))
    for _ in range(MAX_ATTEMPTS):
        await desk.ticks()
    held = await desk.held(1)
    assert held is not None
    assert (held.due, held.attempts) == (False, MAX_ATTEMPTS)


async def test_feedback_is_kept_and_read_back_since_a_time(desk: Desk) -> None:
    said = Feedback(story_id=story_id(1), story_version=1, reaction="more", said_via="imessage", said_at=NOW)
    earlier = replace_said(said, NOW - timedelta(days=1))
    await desk.author.record(AUTHOR, said)
    await desk.author.record(AUTHOR, earlier)
    assert await desk.author.feedback(AUTHOR, NOW - timedelta(hours=1)) == (said,)


def replace_said(feedback: Feedback, at: datetime) -> Feedback:
    return feedback.model_copy(update={"said_at": at})


# --- The profile's changes


@pytest.mark.parametrize(
    ("before", "after", "made"),
    [
        (None, draft(), ("volume-changed",)),
        (draft(), draft(1, mutes=(FOOTBALL,)), ("mute-added",)),
        (draft(mutes=(FOOTBALL,)), draft(1), ()),
        (draft(), draft(1, interests=()), ("interest-removed",)),
        (draft(), draft(1, interests=(ROBOTS, ROCKETS)), ()),
        (draft(), draft(1, publishers=(PublisherLean(host=Host("a.example"), lean="avoid"),)), ("publisher-avoided",)),
        (draft(), draft(1, publishers=(PublisherLean(host=Host("a.example"), lean="prefer"),)), ()),
        (draft(), draft(1, volume=6), ("volume-changed",)),
        (draft(), draft(1, keep_at=0.9), ()),
        (
            draft(),
            draft(1, interests=(), mutes=(FOOTBALL,), volume=1),
            ("mute-added", "interest-removed", "volume-changed"),
        ),
    ],
    ids=["first", "mute", "unmute", "remove", "add", "avoid", "prefer", "volume", "keep-at", "several"],
)
async def test_a_write_names_the_gated_changes_it_makes(
    before: ProfileDraft | None, after: ProfileDraft, made: tuple[str, ...]
) -> None:
    async with in_memory() as units:
        desk = Desk(units, Models(), ManualClock(NOW))
        if before is not None:
            await desk.profile(before)
        written = await desk.profile(after, dry_run=True)
    assert isinstance(written, ProfileWritten)
    assert written.changes == made


# --- Postgres


def test_the_revisions_make_the_mapped_tables() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), InterestDeskBase.metadata) == []
        engine.dispose()


# --- HTTP


PASSWORD: Final = token_urlsafe(24)
LOGINS: Final = ConfiguredLogins(
    (
        Credential(AUTHOR, "author", sha256(PASSWORD.encode()).hexdigest()),
        Credential(ConsumerName("a-reader"), "feed", sha256(PASSWORD.encode()).hexdigest()),
    )
)


def _app(units: UnitOfWork[InterestDeskScope]) -> FastAPI:
    app = FastAPI()
    routes.install(app, author=Author(units), logins=LOGINS)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app")


def _basic(name: str, password: str) -> dict[str, str]:
    return {"authorization": f"Basic {b64encode(f'{name}:{password}'.encode()).decode()}"}


@pytest.mark.parametrize(
    "headers",
    [{}, _basic("hermes", "wrong"), _basic("a-reader", PASSWORD), _basic("nobody", PASSWORD)],
    ids=["none", "wrong", "other-scope", "no-such-name"],
)
async def test_only_an_author_login_reaches_the_profile(headers: dict[str, str]) -> None:
    async with in_memory() as units, _client(_app(units)) as client:
        answer = await client.get("/v1/profile", headers=headers)
    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == 'Basic realm="interest"'


async def test_the_author_writes_and_reads_the_profile_and_feedback_over_http() -> None:
    auth = _basic("hermes", PASSWORD)
    body = draft().model_dump(mode="json", by_alias=True)
    async with in_memory() as units, _client(_app(units)) as client:
        assert (await client.get("/v1/profile", headers=auth)).status_code == 404
        dry = await client.put("/v1/profile", params={"dry-run": "true"}, json=body, headers=auth)
        assert dry.json() == {"version": 1, "changes": ["volume-changed"], "dryRun": True}
        assert (await client.get("/v1/profile", headers=auth)).status_code == 404
        assert (await client.put("/v1/profile", json=body, headers=auth)).json()["version"] == 1
        stale = await client.put("/v1/profile", json=body, headers=auth)
        assert (stale.status_code, stale.json()) == (409, {"detail": {"current": 1}})
        profile = Profile.model_validate((await client.get("/v1/profile", headers=auth)).json())
        assert (profile.version, profile.interests) == (1, (ROBOTS,))
        said = Feedback(story_id=story_id(1), story_version=1, reaction="less", said_via="imessage", said_at=NOW)
        posted = await client.post("/v1/feedback", json=said.model_dump(mode="json", by_alias=True), headers=auth)
        assert posted.status_code == 204
        read = await client.get("/v1/feedback", params={"since": (NOW - timedelta(1)).isoformat()}, headers=auth)
        assert [Feedback.model_validate(each) for each in read.json()] == [said]
        naive = await client.get("/v1/feedback", params={"since": "2026-12-21T00:00:00"}, headers=auth)
        assert naive.status_code == 400
