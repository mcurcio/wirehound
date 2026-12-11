"""Story desk's event handlers. Every event brings a half of its item (a sighting or evidence), which is held. Then at
most one item is placed: the event's own when it needs it, else the one that has waited longest. ``prepare`` asks the
models; ``apply`` asks none, checks that what they were asked about still stands, and answers ``Stale`` if not."""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Final, final

from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, Member
from contracts.protocol import Envelope, OutgoingEvent
from contracts.published import Lead
from events.emitter import Emitter
from events.handler import MAX_ATTEMPTS, Applied, Stale
from persistence.ports import Actor, EventCause, Parked, UnitOfWork
from primitives.clock import Clock
from primitives.result import Ok
from story_desk.domain.headline import ANY_ITEM_EVENT, words_of
from story_desk.domain.placement import (
    Development,
    ModelFailed,
    New,
    NotOffered,
    PlacementError,
    Same,
    SameStoryAnswer,
    accept,
    is_attempt,
    reason_of,
)
from story_desk.domain.story import Story, as_event, found, joined, reread, sighted, worth_telling
from story_desk.domain.versions import titles_of
from story_desk.ports import Placement, Placer, ReadyItem, StoryDeskScope

_LOG: Final = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class Judged:
    """One item and where it goes: the event's own, or one that waited."""

    item: ReadyItem
    held_story: StoryId | None
    """The story that held the item's last text when it was judged."""
    placement: Placement


type Plan = Judged | Parked | None
"""``Parked``: waiting work with nothing to place. ``None``: the event is only held."""

_MOVED: Final = Stale("what the item was judged by has changed meanwhile")
_STORY_MOVED: Final = Stale("the story was written meanwhile")


@final
class _Desk:
    """What both handlers do with an item, whichever half of it an event brings."""

    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._placer = placer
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
                item = await scope.held.ready(ItemId(parked.subject))
                if item is None:
                    return parked
            return None if item is None else (item, await scope.stories.story_of_item(item.item_id))

        match await self._units.run(Actor("story-desk", EventCause(event.id)), read):
            case (item, held_story):
                return Judged(item, held_story, await self._placer.place(item, held_story))
            case nothing_to_place:
                return nothing_to_place

    async def carry_out[D: (ItemSeen, ItemEvidence)](
        self, event: Envelope[D], plan: Plan, scope: StoryDeskScope, *, seen: datetime | None
    ) -> Applied | Stale:
        """``plan``, with the event's half already held; ``seen`` is when, if the event is a new sighting."""
        own = event.data.item_id
        judged = plan if isinstance(plan, Judged) else None
        if judged is not None:
            # Before any story is written: whoever waits here holds no story that the one placing could wait for.
            await scope.index.one_at_a_time()
        if (judged is None or judged.item.item_id != own) and await scope.held.ready(own) is not None:
            return Stale("the item became ready meanwhile")
        told: tuple[OutgoingEvent, ...] = ()
        if judged is not None:
            changed = await self._place(judged, scope)
            if isinstance(changed, Stale):
                return changed
            told = tuple(self._emitter.emit(as_event(story), cause=event) for story in changed)
        if seen is not None:
            await self._see_again(own, seen, scope)
        if isinstance(plan, Parked):
            await self._drop(plan, scope)
        return Applied(emit=told)

    async def _place(self, judged: Judged, scope: StoryDeskScope) -> list[Story] | Stale:
        """The stories a reader sees changed: one or none."""
        placement, held_story = judged.placement, judged.held_story
        item = await scope.held.ready(placement.item_id)
        if (
            item is None
            or item.evidence.revision != judged.item.evidence.revision
            or await scope.stories.story_of_item(item.item_id) != held_story
        ):
            return _MOVED
        outcome = placement.outcome
        if isinstance(outcome, ModelFailed | NotOffered):
            if await self._wait(item.item_id, outcome, scope) == "parked":
                return []
            outcome, answered = await self._unjudged(item, held_story, scope), False
        elif await self._still_stands(item, outcome, judged, scope):
            answered = placement.vector is not None  # else there was nothing to ask them
        else:
            return _MOVED
        changed = await (
            self._join(item, outcome.story_id, placement, scope)
            if isinstance(outcome, Same)
            else self._found(item, outcome, judged, scope)
        )
        if not isinstance(changed, Stale):
            await scope.waiting.done(item.item_id)
            if answered:
                await scope.answers.note()
        return changed

    async def _still_stands(
        self, item: ReadyItem, outcome: Same | Development | New, judged: Judged, scope: StoryDeskScope
    ) -> bool:
        """Whether the same stories would be offered now, and the answer still be taken as it was: a title that has
        joined a story meanwhile can have told the item apart from it."""
        placement = judged.placement
        offered = await self._placer.offered(scope, item, placement.vector, judged.held_story)
        near = [each.near for each in offered]
        if {each.story_id for each in near} != set(placement.offered):
            return False
        return not near or accept(SameStoryAnswer(answer=outcome), near, item.evidence) == Ok(outcome)

    async def _wait(self, item_id: ItemId, error: PlacementError, scope: StoryDeskScope) -> str:
        counts = is_attempt(error, others_answered=await scope.answers.since_tried(item_id))
        put_back = scope.waiting.failed if counts else scope.waiting.park
        answer = await put_back(item_id, reason_of(error), ANY_ITEM_EVENT)
        if answer == "lost":
            _LOG.warning("item %s is placed without a judgement after its last attempt: %s", item_id, reason_of(error))
        return answer

    async def _unjudged(self, item: ReadyItem, held_story: StoryId | None, scope: StoryDeskScope) -> Same | New:
        """Where an item goes that no judge could answer for: a story of its own, unless its story merely gets its first
        text."""
        if held_story is not None and await scope.stories.get(held_story) is not None:
            offered = await self._placer.offered(scope, item, None, held_story)
            if not offered:
                return Same(story_id=held_story)
        return New()

    async def _join(
        self, item: ReadyItem, story_id: StoryId, placement: Placement, scope: StoryDeskScope
    ) -> list[Story] | Stale:
        before, now = await scope.stories.get(story_id), self._clock.now()
        if before is None:
            return _STORY_MOVED
        member, versions = _member(item), titles_of(item.evidence)
        if any(each.item_id == item.item_id for each in before.members):
            after = reread(before, member, versions, placement.words, now=now)
        else:
            after = joined(before, member, versions, item.sighting.sighted_at, now=now)
        after = sighted(after, item.last_sighted_at, now=now)
        if await scope.stories.save(after, over=before.version) == "moved":
            return _STORY_MOVED
        # A story means what its lead says: the text it is told with from now on, or any when it had no vector.
        if (
            placement.vector is not None
            and item.item_id == after.lead_item_id
            and (placement.words is not None or await scope.index.get(story_id) is None)
        ):
            await scope.index.put(story_id, placement.vector)
        return [after] if worth_telling(before, after) else []

    async def _found(
        self, item: ReadyItem, outcome: Development | New, judged: Judged, scope: StoryDeskScope
    ) -> list[Story] | Stale:
        first, now, held_story = item.sighting, self._clock.now(), judged.held_story
        words = judged.placement.words or words_of(None, judged.placement.title, readable=False)
        story = found(
            _member(item),
            Lead(url=first.link, publisher=first.publisher, readable=item.evidence.readable),
            words.headline,
            words.summary,
            titles_of(item.evidence),
            # What an address says now was not there when it was first seen: another story tells that.
            first.sighted_at if held_story is None else item.last_sighted_at,
            outcome.follows if isinstance(outcome, Development) else held_story,
            held=held_story is not None,
            now=now,
        )
        story = sighted(story, item.last_sighted_at, now=now)
        if await scope.stories.save(story, over=None) == "moved":
            return _STORY_MOVED
        if judged.placement.vector is not None:
            await scope.index.put(story.story_id, judged.placement.vector)
        return [story]

    async def _see_again(self, item_id: ItemId, seen: datetime, scope: StoryDeskScope) -> None:
        """Kept here and not published: nothing a reader sees has changed, and a list page shows most of its entries
        again at every read. Consumers hold the sightings' times as of the story's last real change."""
        story_id = await scope.stories.story_of_item(item_id)
        while story_id is not None:
            story = await scope.stories.get(story_id)
            if story is None:  # it has a member, so it is held: with a headline or link no reader may see any more
                return
            moved = sighted(story, seen, now=self._clock.now())
            if moved == story or await scope.stories.save(moved, over=story.version) == "saved":
                return
            # Another transaction has just committed a change of it: what is read next includes that.

    async def _drop(self, parked: Parked, scope: StoryDeskScope) -> None:
        """Waiting work that had nothing to place: the item is placed already, or its record cannot be used any more,
        and then the attempts end it lost and counted."""
        item_id = ItemId(parked.subject)
        if await scope.held.ready(item_id) is not None:
            return
        if await scope.stories.story_of_item(item_id) is not None:
            await scope.waiting.done(parked.subject)
        else:
            await scope.waiting.failed(parked.subject, parked.reason, ANY_ITEM_EVENT)


def _member(item: ReadyItem) -> Member:
    first = item.sighting
    return Member(
        item_id=first.item_id,
        revision=item.evidence.revision,
        readable=item.evidence.readable,
        source_id=first.source_id,
        publisher=first.publisher,
        link=first.link,
    )


class ItemSeenHandler:
    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        """``units`` serves ``prepare``'s short read-only transactions."""
        self._desk = _Desk(placer, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemSeen], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        new = await scope.held.hold_sighting(event.data) == "new"  # else another event has carried this sighting
        return await self._desk.carry_out(event, prepared, scope, seen=event.data.sighted_at if new else None)


class ItemEvidenceHandler:
    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        self._desk = _Desk(placer, units, emitter, clock)

    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> Plan:
        return await self._desk.plan(event, attempt)

    async def apply(self, event: Envelope[ItemEvidence], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        await scope.held.hold_evidence(event.data)  # older than what is held: nothing changes
        return await self._desk.carry_out(event, prepared, scope, seen=None)
