"""The handler shape that makes rule 3 structural: outside calls happen in ``prepare``, which has no transaction;
``apply`` gets the transaction's repositories and nothing else from the intake."""

from dataclasses import dataclass
from typing import Final, Protocol, final

from contracts.protocol import Envelope, EventPayload, OutgoingEvent
from persistence.ports import TransactionScope

MAX_ATTEMPTS: Final = 5
"""Intake's hard cap on prepare/apply rounds for one delivery; past it the delivery fails 503 (alerted). A handler
that can keep going stale parks its work before this (Story desk's ``index-kept-moving``)."""


@final
@dataclass(frozen=True, slots=True)
class Applied:
    """Committed; ``emit`` becomes the reply (and is stored with the work)."""

    emit: tuple[OutgoingEvent, ...]


@final
@dataclass(frozen=True, slots=True)
class Stale:
    """What ``prepare`` read has moved (another transaction committed first): roll back, prepare again."""

    reason: str


class EventHandler[D: EventPayload, P, S: TransactionScope](Protocol):
    """One event type's handler in one service.

    ``prepare`` may read through its own short units of work and make at most one outside call (a fetch, or one
    item's model calls: rule 4); it never writes. ``apply`` runs inside the intake's transaction, after the subject
    lock, and must not call outside the database. Domain failures are written as waiting work and still return
    ``Applied`` (rule 5). ``attempt`` counts rounds that ended ``Stale`` (0 first)."""

    async def prepare(self, event: Envelope[D], attempt: int) -> P: ...

    async def apply(self, event: Envelope[D], prepared: P, scope: S) -> Applied | Stale: ...


@final
class Route[S: TransactionScope]:
    """An event type bound to its handler, with the payload type erased so one intake holds many."""

    def __init__[D: EventPayload, P](self, payload: type[D], handler: EventHandler[D, P, S]) -> None:
        """The event type is ``payload.event_type``; two routes for one type are refused at intake construction."""
        raise NotImplementedError
