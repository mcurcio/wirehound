"""Story desk's event handlers. Every event brings a half of its item (a sighting or evidence), which is held. Then at
most one item revision is placed: the event's own when it is ready, else the one that has waited longest
(``waiting.oldest(ANY_ITEM_EVENT)``; never on the event's last round). ``prepare`` runs ``Placing.decide`` with no
transaction open; ``apply`` holds the half, runs ``Placing.commit`` and emits ``StoryChanged`` for each story whose
record changed, told anew or quietly. A held member sighted again moves its stories' ``last_seen`` and is not published
(unchanged from S2)."""

from datetime import datetime
from typing import final

from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen
from contracts.protocol import Envelope, OutgoingEvent
from events.emitter import Emitter
from events.handler import MAX_ATTEMPTS, Applied, Stale
from persistence.ports import Actor, EventCause, Parked, UnitOfWork
from primitives.clock import Clock
from story_desk.app import failures
from story_desk.app.placing import Decision, Placing
from story_desk.domain.headline import ANY_ITEM_EVENT
from story_desk.domain.placement import ItemRevisionRef
from story_desk.domain.story import as_event, sighted
from story_desk.ports import ReadyItem, StoryDeskScope

type Plan = Decision | Parked | None
"""``Parked``: waiting work with nothing to place (handed to ``failures.drop``). ``None``: the event is only held."""


@final
class _Desk:
    """What both handlers do with an item, whichever half of it an event brings."""

    def __init__(self, placing: Placing, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._placing = placing
        self._units = units
        self._emitter = emitter
        self._clock = clock

    async def plan[D: (ItemSeen, ItemEvidence)](self, event: Envelope[D], attempt: int) -> Plan:
        own = event.data.item_id

        async def read(scope: StoryDeskScope) -> tuple[ReadyItem, StoryId | None] | Parked | None:
            item = await scope.held.ready(own, arriving=event.data)
            # The last round resumes nothing: events handled at once resume the same item, which one of them places, and
            # an event is not to fail for the others'.
            if item is None and attempt < MAX_ATTEMPTS - 1:
                parked = await scope.waiting.oldest(ANY_ITEM_EVENT)
                if parked is None:
                    return None
                item = await scope.held.ready(ItemRevisionRef.of_subject(parked.subject).item_id)
                if item is None:
                    return parked
            return None if item is None else (item, await scope.stories.story_of_item(item.item_id))

        match await self._units.run(Actor("story-desk", EventCause(event.id)), read):
            case (item, held_story):
                return await self._placing.decide(item, held_story)
            case nothing_to_place:
                return nothing_to_place

    async def carry_out[D: (ItemSeen, ItemEvidence)](
        self, event: Envelope[D], plan: Plan, scope: StoryDeskScope, *, seen: datetime | None
    ) -> Applied | Stale:
        """``plan``, with the event's half already held; ``seen`` is when, if the event is a new sighting."""
        own = event.data.item_id
        decision = plan if isinstance(plan, Decision) else None
        if (decision is None or decision.item.item_id != own) and await scope.held.ready(own) is not None:
            return Stale("the item became ready meanwhile")
        told: tuple[OutgoingEvent, ...] = ()
        if decision is not None:
            changed = await self._placing.commit(scope, decision)
            if isinstance(changed, Stale):
                return changed
            told = tuple(self._emitter.emit(as_event(story), cause=event) for story in changed)
        if seen is not None:
            await self._see_again(event.data.item_id, seen, scope)
        if isinstance(plan, Parked):
            await failures.drop(scope, plan)
        return Applied(emit=told)

    async def _see_again(self, item_id: ItemId, seen: datetime, scope: StoryDeskScope) -> None:
        """Kept here and not published: nothing a reader sees has changed, and a list page shows most of its entries
        again at every read. Consumers hold the sightings' times as of the story's last real change."""
        story_id = await scope.stories.story_of_item(item_id)
        while story_id is not None:
            story = await scope.stories.get(story_id)
            if story is None:  # it has a member, so it is held: with a headline or link no reader may see any more
                return
            moved = sighted(story, seen, now=self._clock.now())
            if moved == story or await scope.stories.save(moved, over=story.revision) == "saved":
                return
            # Another transaction has just committed a change of it: what is read next includes that.


@final
class ItemSeenHandler:
    def __init__(self, placing: Placing, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        """``units`` serves ``prepare``'s short read-only transactions."""
        self._desk = _Desk(placing, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemSeen], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        new = await scope.held.hold_sighting(event.data) == "new"  # else another event has carried this sighting
        return await self._desk.carry_out(event, prepared, scope, seen=event.data.sighted_at if new else None)


@final
class ItemEvidenceHandler:
    def __init__(self, placing: Placing, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._desk = _Desk(placing, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemEvidence], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        await scope.held.hold_evidence(event.data)  # older than what is held: nothing changes
        return await self._desk.carry_out(event, prepared, scope, seen=None)
