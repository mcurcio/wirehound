"""Rule 7 (S4): an owner answers ``ReplayRequested`` for its topics a page at a time; a copy holder asks."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, final

from contracts.internal.events import ReplayRequested
from contracts.protocol import Envelope, EventPayload, LogicalTopic
from events.emitter import Emitter
from events.handler import Applied, Stale
from persistence.ports import TransactionScope


@final
@dataclass(frozen=True, slots=True)
class StatePage:
    """Current-state payloads in the owner's order, and the mark to continue after (``None``: last page)."""

    payloads: tuple[EventPayload, ...]
    next_after: str | None


class StatePages[S: TransactionScope](Protocol):
    """One owned topic's current state, paged; implemented by the owner's repository adapter."""

    async def page(self, scope: S, after: str | None, limit: int) -> StatePage: ...


@final
class ReplayResponder[S: TransactionScope]:
    """``EventHandler[ReplayRequested, None, S]``: a request for a topic this service does not own replies empty;
    for an owned topic, one page with ``replay: true`` plus, unless last, the next ``ReplayRequested``."""

    def __init__(self, owned: Mapping[LogicalTopic, StatePages[S]], emitter: Emitter, *, page_size: int) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[ReplayRequested], attempt: int) -> None:
        raise NotImplementedError

    async def apply(self, event: Envelope[ReplayRequested], prepared: None, scope: S) -> Applied | Stale:
        raise NotImplementedError
