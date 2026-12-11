"""Story desk's event handlers. ``prepare`` reads (and, S2, embeds and judges); ``apply`` re-checks readiness and
(S2) which stories were near inside the transaction and returns ``Stale`` if either moved."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, assert_never, final

from checked_line.line import CheckedLine
from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, Member
from contracts.protocol import Envelope, OutgoingEvent
from contracts.published import Lead
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import Actor, EventCause, UnitOfWork
from primitives.clock import Clock
from story_desk.domain.headline import ANY_ITEM_EVENT
from story_desk.domain.placement import (
    AskJudge,
    LineRefused,
    ModelFailed,
    NewStory,
    NotOffered,
    Sighting,
    reason_of,
)
from story_desk.domain.story import Story, as_event, found, sighted
from story_desk.ports import Placement, Placer, ReadyItem, StoryDeskScope


@final
@dataclass(frozen=True, slots=True)
class NotReady:
    """The item's first sighting or evidence was missing when ``prepare`` read it; ``apply`` holds the event and,
    if the item became ready meanwhile, returns ``Stale`` so it is placed on the next round."""


@final
@dataclass(frozen=True, slots=True)
class HeldSighting:
    """The item already belongs to a story: ``apply`` notes when it was seen again and tells nobody."""

    story_id: StoryId


type Plan = NotReady | HeldSighting | Placement


_PLACED_MEANWHILE: Final = Stale("the item was placed meanwhile")


@final
class _Desk:
    """What both handlers do with an item, whichever half of it an event brings."""

    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._placer = placer
        self._units = units
        self._emitter = emitter
        self._clock = clock

    async def plan[D: (ItemSeen, ItemEvidence)](self, event: Envelope[D], attempt: int) -> Plan:
        item_id = event.data.item_id

        async def read(scope: StoryDeskScope) -> HeldSighting | ReadyItem | None:
            story_id = await scope.stories.story_of_item(item_id)
            if story_id is not None:
                return HeldSighting(story_id)
            return await scope.held.ready(item_id, arriving=event.data)

        held = await self._units.run(Actor("story-desk", EventCause(event.id)), read)
        match held:
            case None:
                return NotReady()
            case HeldSighting():
                return held
            case ReadyItem():
                return await self._placer.place(held, None, attempt)

    async def carry_out[D: (ItemSeen, ItemEvidence)](
        self, event: Envelope[D], plan: Plan, scope: StoryDeskScope, *, seen: datetime | None
    ) -> Applied | Stale:
        """``plan`` for the event's item, its half already held; ``seen`` is when, if the event is a sighting."""
        item_id = event.data.item_id
        # First: taking the waiting work also waits for another event that is resuming this very item, so what is
        # read next includes the story that event gave it.
        changed = await self._resume(item_id, scope)
        match plan:
            case NotReady():
                if await scope.stories.story_of_item(item_id) is not None:
                    return _PLACED_MEANWHILE
                if await scope.held.ready(item_id) is not None:
                    return Stale("the item's other half came meanwhile")
            case HeldSighting(story_id=story_id):
                if seen is not None:
                    await self._see_again(story_id, seen, scope)
            case Placement():
                item = await scope.held.ready(item_id)
                if item is None:
                    return _PLACED_MEANWHILE
                changed += await self._place(item, plan, scope)
            case _:
                assert_never(plan)
        return Applied(emit=tuple(self._event(story, event) for story in changed))

    def _event[D: (ItemSeen, ItemEvidence)](self, story: Story, cause: Envelope[D]) -> OutgoingEvent:
        return self._emitter.emit(as_event(story), cause=cause)

    async def _resume(self, but: ItemId, scope: StoryDeskScope) -> list[Story]:
        """Place every waiting item again, ``but`` the event's own, which has its plan; each counts an attempt.

        The placer runs inside the transaction here: ``LinkPlacer`` makes no outside call. A placer that does has to
        judge a resumed item in ``prepare`` (S2)."""
        changed: list[Story] = []
        for parked in await scope.waiting.due(ANY_ITEM_EVENT):
            item_id = ItemId(parked.subject)
            if item_id == but:
                continue
            item = await scope.held.ready(item_id)
            if item is None:
                # Placed already; or its record cannot be used any more, and then the attempts end it lost and counted.
                if await scope.stories.story_of_item(item_id) is not None:
                    await scope.waiting.done(parked.subject)
                continue
            changed += await self._place(item, await self._placer.place(item, None, 0), scope)
        return changed

    async def _place(self, item: ReadyItem, placement: Placement, scope: StoryDeskScope) -> list[Story]:
        """The stories that changed: one, or none when the item has to wait."""
        item_id = item.sighting.item_id
        match placement.outcome:
            case NewStory(follows=follows):
                if placement.headline is None:
                    raise ValueError("a new story needs a headline")
                held = await scope.stories.story_of_item(item_id) is not None
                story = self._found(item, placement.headline, follows, held=held)
                await scope.stories.save(story)
                await scope.waiting.done(item_id)
                return [story]
            case ModelFailed() | NotOffered() | LineRefused() as error:
                await scope.waiting.park(item_id, reason_of(error), ANY_ITEM_EVENT)
                return []
            case Sighting() | AskJudge():
                raise ValueError("a ready item has no story yet, and a placer answers its own judge")
            case _:
                assert_never(placement.outcome)

    def _found(self, item: ReadyItem, headline: CheckedLine, follows: StoryId | None, *, held: bool) -> Story:
        first, now = item.sighting, self._clock.now()
        story = found(
            Member(
                item_id=first.item_id,
                revision=item.evidence.revision,
                readable=item.evidence.readable,
                source_id=first.source_id,
                publisher=first.publisher,
                link=first.link,
            ),
            Lead(url=first.link, publisher=first.publisher, readable=item.evidence.readable),
            headline,
            first.sighted_at,
            follows,
            held=held,
            now=now,
        )
        return sighted(story, item.last_sighted_at, now=now)

    async def _see_again(self, story_id: StoryId, seen: datetime, scope: StoryDeskScope) -> None:
        """Kept here and not published: nothing a reader sees has changed, and a list page shows most of its entries
        again at every read. Consumers hold the sightings' times as of the story's last real change."""
        story = await scope.stories.get(story_id)
        if story is None:  # it has a member, so it is held: with a headline or link no reader may see any more
            return
        moved = sighted(story, seen, now=self._clock.now())
        if moved != story:
            await scope.stories.save(moved)


class ItemSeenHandler:
    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        """``units`` serves ``prepare``'s short read-only transactions."""
        self._desk = _Desk(placer, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemSeen], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        if await scope.held.hold_sighting(event.data) == "held":
            return Applied(emit=())  # another event carried this sighting: its events are already durable (rule 6)
        return await self._desk.carry_out(event, prepared, scope, seen=event.data.sighted_at)


class ItemEvidenceHandler:
    """Newer evidence for an item that has a story is held; the story's headline stays."""

    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._desk = _Desk(placer, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemEvidence], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        if await scope.held.hold_evidence(event.data) == "stale":
            return Applied(emit=())
        return await self._desk.carry_out(event, prepared, scope, seen=None)
