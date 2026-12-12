"""Story desk's event handlers. Every event brings a half of its item (a sighting or evidence), which is held. Then at
most one item revision is placed: the event's own when it is ready, else the one that has waited longest
(``waiting.oldest(ANY_ITEM_EVENT)``; never on the event's last round). ``prepare`` runs ``Placing.decide`` with no
transaction open; ``apply`` holds the half, runs ``Placing.commit`` and emits ``StoryChanged`` for each story a reader
sees changed. A held member sighted again moves its stories' ``last_seen`` and is not published (unchanged from S2)."""

from typing import final

from contracts.internal.events import ItemEvidence, ItemSeen
from contracts.protocol import Envelope
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import Parked, UnitOfWork
from primitives.clock import Clock
from story_desk.app.placing import Decision, Placing
from story_desk.ports import StoryDeskScope

type Plan = Decision | Parked | None
"""``Parked``: waiting work with nothing to place (handed to ``failures.drop``). ``None``: the event is only held."""


@final
class ItemSeenHandler:
    def __init__(self, placing: Placing, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        """``units`` serves ``prepare``'s short read-only transactions."""
        raise NotImplementedError

    async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> Plan:
        raise NotImplementedError

    async def apply(self, event: Envelope[ItemSeen], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        raise NotImplementedError


@final
class ItemEvidenceHandler:
    def __init__(self, placing: Placing, units: UnitOfWork[StoryDeskScope], emitter: Emitter, clock: Clock) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[ItemEvidence], attempt: int) -> Plan:
        raise NotImplementedError

    async def apply(self, event: Envelope[ItemEvidence], prepared: Plan, scope: StoryDeskScope) -> Applied | Stale:
        raise NotImplementedError
