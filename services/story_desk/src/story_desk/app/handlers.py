"""Story desk's event handlers. An item event only stores: it brings a half of its item (a sighting or evidence), which
is held, and a held member sighted again moves its story's ``last_seen`` (not published). It asks no model, so items
are taken in at any rate and at no cost. A tick places: one item revision, chosen from what is held, never from the
event. So what a model is paid for is one item a tick, however many events come at once, and stopping the ticks' hop
stops the spending while items are still taken in."""

from datetime import datetime, timedelta
from typing import Final, final

from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, Tick
from contracts.protocol import Envelope
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import Actor, EventCause, Parked, UnitOfWork
from primitives.clock import Clock
from story_desk.app import failures
from story_desk.app.placing import Decision, Placing
from story_desk.domain.headline import NEXT_TICK
from story_desk.domain.pace import Pace
from story_desk.domain.placement import ItemRevisionRef
from story_desk.domain.story import as_event, sighted
from story_desk.ports import ReadyItem, StoryDeskScope

_SERVICE: Final = "story-desk"


@final
class ItemSeenHandler:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[ItemSeen], prepared: None, scope: StoryDeskScope) -> Applied | Stale:
        if await scope.held.hold_sighting(event.data) == "new":  # else another event has carried this sighting
            await self._see_again(event.data.item_id, event.data.sighted_at, scope)
        return Applied(emit=())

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
class ItemEvidenceHandler:
    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> None:
        return None

    async def apply(self, event: Envelope[ItemEvidence], prepared: None, scope: StoryDeskScope) -> Applied | Stale:
        await scope.held.hold_evidence(event.data)  # older than what is held: nothing changes
        return Applied(emit=())


type Plan = Decision | Parked | None
"""``Parked``: waiting work with nothing to place (handed to ``failures.drop``). ``None``: nothing to do."""


@final
class TickHandler:
    """Places one item revision: the newest item never tried (``held.next_untried``), else the one that has waited
    longest since its last try (``waiting.oldest(NEXT_TICK)``). None is ever too old to place, but on a minute that is
    not the old items' turn (``pace``) only news is looked at. ``StoryChanged`` is
    emitted for the story whose record changed, told anew or quietly.

    The item is taken in hand (``ports.InHand``) in the transaction that chooses it. A try that then ends without
    saying how, because its handling raised or the process was stopped, leaves it there: the next tick, or the same one
    sent again, puts it behind the others, so no item can keep the rest from being placed.

    A tick older than ``oldest_tick`` does nothing: after a pause the ticks missed would all be placed at once. Nor
    does a round after a ``Stale`` one: the item moved while it was judged, and the next tick takes it as it is then,
    so one delivery never asks for two judgements. Meant for a hop that sends one tick at a time: the pace of the
    spending is the hop's."""

    def __init__(
        self,
        placing: Placing,
        units: UnitOfWork[StoryDeskScope],
        emitter: Emitter,
        clock: Clock,
        *,
        oldest_tick: timedelta,
        pace: Pace,
    ) -> None:
        """``units`` serves ``prepare``'s short transactions."""
        self._placing = placing
        self._units = units
        self._emitter = emitter
        self._clock = clock
        self._oldest_tick = oldest_tick
        self._pace = pace

    async def prepare(self, event: Envelope[Tick], attempt: int) -> Plan:
        actor = Actor(_SERVICE, EventCause(event.id))
        if attempt > 0:
            await self._units.run(actor, lambda scope: scope.in_hand.put_down())
            return None
        if event.data.is_older_than(self._oldest_tick, now=self._clock.now()):
            return None
        since = self._pace.news_only_since(event.data.slot)
        match await self._units.run(actor, lambda scope: _next(scope, since)):
            case (item, held_story):
                return await self._placing.decide(item, held_story)
            case nothing_to_place:
                return nothing_to_place

    async def apply(self, event: Envelope[Tick], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        match prepared:
            case None:
                return Applied(emit=())
            case Parked():
                await failures.drop(scope, prepared)
                return Applied(emit=())
            case Decision():
                changed = await self._placing.commit(scope, prepared)
                if isinstance(changed, Stale):
                    return changed
                await scope.in_hand.put_down()
                return Applied(emit=tuple(self._emitter.emit(as_event(story), cause=event) for story in changed))


async def _next(scope: StoryDeskScope, since: datetime | None) -> tuple[ReadyItem, StoryId | None] | Parked | None:
    """The item to place, taken in hand: with ``since``, one first seen since."""
    await scope.placements.one_at_a_time()  # two ticks at once take two items
    if (left := await scope.in_hand.left()) is not None:
        await failures.unfinished(scope, left)
        await scope.in_hand.put_down()
    chosen = await scope.held.next_untried(seen_since=since) or await _longest_waiting(scope, since)
    if chosen is None or isinstance(chosen, Parked):
        return chosen
    await scope.in_hand.take(chosen.revision.subject)
    return chosen, await scope.stories.story_of_item(chosen.item_id)


async def _longest_waiting(scope: StoryDeskScope, since: datetime | None) -> ReadyItem | Parked | None:
    """Asked once no item is untried, so an item whose newest revision is ready waits under that revision."""
    while (
        parked := await (
            scope.waiting.oldest(NEXT_TICK)
            if since is None
            else scope.held.longest_waiting(NEXT_TICK, seen_since=since)
        )
    ) is not None:
        item = await scope.held.ready(ItemRevisionRef.of_subject(parked.subject).item_id)
        if item is None:
            return parked
        if item.revision.subject == parked.subject:
            return item
        await scope.waiting.done(parked.subject)  # left of an older revision: nothing would ever move it back
    return None
