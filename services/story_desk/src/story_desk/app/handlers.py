"""Story desk's event handlers. ``prepare`` reads (and, S2, embeds and judges); ``apply`` re-checks readiness and
(S2) the index mark inside the transaction and returns ``Stale`` if either moved."""

from dataclasses import dataclass
from typing import final

from contracts.ids import StoryId
from contracts.internal.events import ItemEvidence, ItemSeen
from contracts.protocol import Envelope
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import UnitOfWork
from primitives.clock import Clock
from story_desk.ports import Placement, Placer, StoryDeskScope


@final
@dataclass(frozen=True, slots=True)
class NotReady:
    """The item's first sighting or evidence was missing when ``prepare`` read it; ``apply`` holds the event and,
    if the item became ready meanwhile, returns ``Stale`` so it is placed on the next round."""


@final
@dataclass(frozen=True, slots=True)
class HeldSighting:
    """The item already belongs to a story: ``apply`` moves the story's ``last_seen``."""

    story_id: StoryId


type Plan = NotReady | HeldSighting | Placement


class ItemSeenHandler:
    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        """``units`` serves ``prepare``'s short read-only transactions."""
        raise NotImplementedError

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> Plan:
        raise NotImplementedError

    async def apply(self, event: Envelope[ItemSeen], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        raise NotImplementedError


class ItemEvidenceHandler:
    def __init__(self, placer: Placer, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> Plan:
        raise NotImplementedError

    async def apply(self, event: Envelope[ItemEvidence], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        raise NotImplementedError
