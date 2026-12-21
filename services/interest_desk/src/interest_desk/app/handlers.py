"""Interest desk's event handlers. ``StoryChanged`` holds the story and, when its ``version`` grew, judges it; a
quiet join (same ``version``, new ``revision``) makes no new verdict. ``StoryGone`` tells ``gone``. ``Tick`` judges the
stories due (``StoryRepository.due``): told within the re-judge window under another profile version, or a judgement
that could not finish.

``prepare`` reads in its own short transaction and judges with no transaction open; ``apply`` reads again, and when
the story or the profile moved meanwhile answers ``Stale`` (prepare again)."""

import logging
from dataclasses import dataclass
from typing import Final, final

from contracts.internal.events import StoryChanged, StoryGone, Tick
from contracts.protocol import Envelope, OutgoingEvent
from contracts.published import Profile
from events.emitter import Emitter
from events.handler import Applied, Stale
from interest_desk.app.judging import Judged, Judging
from interest_desk.domain.scoring import REJUDGE_WINDOW
from interest_desk.domain.story import HeldStory, failed, gone, held_of, judged, never_told
from interest_desk.ports import InterestDeskScope
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.clock import Clock
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

TICK_BATCH: Final = 100
"""Due stories one tick judges at most (placeholder): one embedding call for all of them."""

_SERVICE: Final = "interest-desk"


def _profile_version(profile: Profile | None) -> int:
    return 0 if profile is None else profile.version


@final
@dataclass(frozen=True, slots=True)
class _Read:
    held: HeldStory | None
    profile: Profile | None


@final
@dataclass(frozen=True, slots=True)
class ChangePlan:
    read: _Read
    judged: Result[Judged, str] | None
    """``None``: nothing to judge (an older revision, or a quiet join)."""


class StoryChangedHandler:
    def __init__(self, judging: Judging, units: UnitOfWork[InterestDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._judging = judging
        self._units = units
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[StoryChanged], attempt: int) -> ChangePlan:
        story = event.data

        async def read(scope: InterestDeskScope) -> _Read:
            return _Read(await scope.stories.get(story.story_id), await scope.profiles.current())

        held = await self._units.run(Actor(_SERVICE, EventCause(event.id)), read)
        if not _newer(story, held.held) or (held.held is not None and held.held.judged_now(story.version)):
            return ChangePlan(held, None)
        candidate = held_of(story, held.held)
        match await self._judging.judge((candidate,), held.profile):
            case Ok() as done:
                return ChangePlan(held, done)
            case Err(error=error):
                return ChangePlan(held, Err(error))

    async def apply(
        self, event: Envelope[StoryChanged], prepared: ChangePlan, scope: InterestDeskScope
    ) -> Applied | Stale:
        story = event.data
        now = _Read(await scope.stories.get(story.story_id), await scope.profiles.current())
        if now != prepared.read:
            return Stale("the story or the profile changed meanwhile")
        if not _newer(story, now.held):
            return Applied(emit=())
        held = held_of(story, now.held)
        match prepared.judged:
            case None:
                await scope.stories.save(held)
                return Applied(emit=())
            case Err(error=error):
                _LOG.info("story %s: not judged now (%s); a tick tries again", story.story_id, error)
                await scope.stories.save(failed(held))
                return Applied(emit=())
            case Ok(value=result):
                return Applied(emit=await self._tell(event, held, result, scope))

    async def _tell(
        self, event: Envelope[StoryChanged], held: HeldStory, result: Judged, scope: InterestDeskScope
    ) -> tuple[OutgoingEvent, ...]:
        if not result.judgements:  # past the borderline calls: a tick judges it
            await scope.stories.save(failed(held))
            return ()
        (judgement,) = result.judgements
        saved, told = judged(held, judgement.scored, judgement.profile_version, self._clock.now())
        await scope.stories.save(saved)
        return (self._emitter.emit(told, cause=event),)


def _newer(event: StoryChanged, held: HeldStory | None) -> bool:
    return held is None or event.revision > held.revision


class StoryGoneHandler:
    """No outside call: the story is held as gone and its ``gone`` verdict told."""

    def __init__(self, emitter: Emitter, clock: Clock) -> None:
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[StoryGone], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[StoryGone], prepared: None, scope: InterestDeskScope) -> Applied | Stale:
        story, now = event.data, self._clock.now()
        held = await scope.stories.get(story.story_id)
        if held is not None and held.revision >= story.revision:
            return Applied(emit=())
        profile = await scope.profiles.current()
        saved, told = gone(
            held or never_told(story.story_id, story.revision, now), story.revision, _profile_version(profile), now
        )
        await scope.stories.save(saved)
        return Applied(emit=(self._emitter.emit(told, cause=event),))


@final
@dataclass(frozen=True, slots=True)
class TickPlan:
    stories: tuple[HeldStory, ...]
    profile: Profile | None
    judged: Result[Judged, str]


class TickHandler:
    """Judges up to :data:`TICK_BATCH` due stories, the most recently told first. A story that changed meanwhile was
    judged by its own event and is left as it is."""

    def __init__(self, judging: Judging, units: UnitOfWork[InterestDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._judging = judging
        self._units = units
        self._emitter = emitter
        self._clock = clock

    async def prepare(self, event: Envelope[Tick], attempt: int) -> TickPlan | None:
        async def read(scope: InterestDeskScope) -> tuple[tuple[HeldStory, ...], Profile | None]:
            profile = await scope.profiles.current()
            due = await scope.stories.due(
                TICK_BATCH, profile_version=_profile_version(profile), told_since=self._clock.now() - REJUDGE_WINDOW
            )
            return tuple(due), profile

        stories, profile = await self._units.run(Actor(_SERVICE, EventCause(event.id)), read)
        if not stories:
            return None
        match await self._judging.judge(stories, profile):
            case Ok() as done:
                return TickPlan(stories, profile, done)
            case Err(error=error):
                return TickPlan(stories, profile, Err(error))

    async def apply(
        self, event: Envelope[Tick], prepared: TickPlan | None, scope: InterestDeskScope
    ) -> Applied | Stale:
        if prepared is None:
            return Applied(emit=())
        if await scope.profiles.current() != prepared.profile:
            return Stale("the profile changed meanwhile")
        now, told = self._clock.now(), list[OutgoingEvent]()
        by_id = {story.story_id: story for story in prepared.stories}
        match prepared.judged:
            case Err(error=error):
                _LOG.info("%d due stories not judged now (%s)", len(prepared.stories), error)
                for story in prepared.stories:
                    if await scope.stories.get(story.story_id) == story:
                        await scope.stories.save(failed(story))
                return Applied(emit=())
            case Ok(value=result):
                pass
        for judgement in result.judgements:
            story = by_id[judgement.story_id]
            if await scope.stories.get(story.story_id) != story:
                continue
            saved, verdict = judged(story, judgement.scored, judgement.profile_version, now)
            await scope.stories.save(saved)
            told.append(self._emitter.emit(verdict, cause=event))
        return Applied(emit=tuple(told))
