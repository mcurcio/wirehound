"""The handler shape that makes rule 3 structural: outside calls happen in ``prepare``, which has no transaction;
``apply`` gets the transaction's repositories and nothing else from the intake."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final, Protocol, final

from contracts.ids import EventId
from contracts.protocol import Envelope, EventPayload, EventType, HopHeader, LogicalTopic, OutgoingEvent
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


class Delivery[S: TransactionScope](Protocol):
    """One decoded event and its handler, the payload and prepared types erased."""

    @property
    def event_id(self) -> EventId: ...

    @property
    def subject(self) -> str: ...

    async def prepare(self, attempt: int) -> Callable[[S], Awaitable[Applied | Stale]]:
        """Run the handler's ``prepare``; the answer is its ``apply``, waiting for the transaction's scope."""
        ...


@final
class _Delivery[D: EventPayload, P, S: TransactionScope]:
    def __init__(self, event: Envelope[D], handler: EventHandler[D, P, S]) -> None:
        self._event = event
        self._handler = handler

    @property
    def event_id(self) -> EventId:
        return self._event.id

    @property
    def subject(self) -> str:
        return self._event.subject

    async def prepare(self, attempt: int) -> Callable[[S], Awaitable[Applied | Stale]]:
        prepared = await self._handler.prepare(self._event, attempt)
        return lambda scope: self._handler.apply(self._event, prepared, scope)


_ENVELOPE_HEADERS: Final = {
    "id": HopHeader.ID,
    "source": HopHeader.SOURCE,
    "type": HopHeader.TYPE,
    "subject": HopHeader.SUBJECT,
    "time": HopHeader.TIME,
    "traceparent": HopHeader.TRACEPARENT,
    "replay": HopHeader.REPLAY,
}


@final
class Route[S: TransactionScope]:
    """An event type bound to its handler, with the payload type erased so one intake holds many."""

    def __init__[D: EventPayload, P](self, payload: type[D], handler: EventHandler[D, P, S]) -> None:
        """The event type is ``payload.event_type``; two routes for one type are refused at intake construction."""
        self.event_type: Final[EventType] = payload.event_type
        self.topic: Final[LogicalTopic] = payload.event_topic

        def decode(headers: Mapping[str, str], body: bytes) -> Delivery[S]:
            fields = {field: headers[name] for field, name in _ENVELOPE_HEADERS.items() if name in headers}
            data = payload.model_validate_json(body)
            return _Delivery(Envelope[D].model_validate({**fields, "data": data}), handler)

        self._decode = decode

    def decode(self, headers: Mapping[str, str], body: bytes) -> Delivery[S]:
        """The envelope from the ``ce_*`` headers and the payload from the body; raises ``pydantic.ValidationError``
        when either fails its schema."""
        return self._decode(headers, body)
