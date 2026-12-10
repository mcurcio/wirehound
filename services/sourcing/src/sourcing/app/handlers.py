"""Sourcing's event handlers (``events.handler.EventHandler``)."""

from dataclasses import dataclass
from typing import final

from contracts.internal.events import FetchDue, ReadDue, Tick
from contracts.internal.fetch import FetchError, FetchResult
from contracts.protocol import Envelope
from events.emitter import Emitter
from events.handler import Applied, Stale
from primitives.clock import Clock
from primitives.result import Result
from sourcing.ports import FetcherPort, SourceList, SourcingScope


class TickHandler:
    """No outside call: one ``ReadDue`` per source due at the tick's slot."""

    def __init__(self, sources: SourceList, emitter: Emitter) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[Tick], attempt: int) -> None:
        raise NotImplementedError

    async def apply(self, event: Envelope[Tick], prepared: None, scope: SourcingScope) -> Applied | Stale:
        raise NotImplementedError


@final
@dataclass(frozen=True, slots=True)
class ReadHeld:
    """The read's natural key is already recorded: nothing to do."""


@final
@dataclass(frozen=True, slots=True)
class ReadFetched:
    outcome: Result[FetchResult, FetchError]


class ReadDueHandler:
    """``prepare``: skip a held read, else fetch the source's feed or list page. ``apply``: record the read, add a
    sighting per accepted entry (``ItemSeen`` unless ``held``), ``FetchDue`` per ``first``, and the source's resumed
    waiting work as ``FetchDue`` (trigger ``next_read_of``)."""

    def __init__(self, sources: SourceList, fetcher: FetcherPort, emitter: Emitter, clock: Clock) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[ReadDue], attempt: int) -> ReadHeld | ReadFetched:
        raise NotImplementedError

    async def apply(
        self, event: Envelope[ReadDue], prepared: ReadHeld | ReadFetched, scope: SourcingScope
    ) -> Applied | Stale:
        raise NotImplementedError


class FetchDueHandler:
    """``prepare``: fetch the article or README. ``apply``: save the evidence (``ItemEvidence`` when changed,
    waiting work ``done``), or park it (trigger ``next_read_of`` the item's source) on a ``FetchError``."""

    def __init__(self, fetcher: FetcherPort, emitter: Emitter, clock: Clock) -> None:
        raise NotImplementedError

    async def prepare(self, event: Envelope[FetchDue], attempt: int) -> Result[FetchResult, FetchError]:
        raise NotImplementedError

    async def apply(
        self, event: Envelope[FetchDue], prepared: Result[FetchResult, FetchError], scope: SourcingScope
    ) -> Applied | Stale:
        raise NotImplementedError
