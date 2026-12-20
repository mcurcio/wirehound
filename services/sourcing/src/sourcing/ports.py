"""Sourcing's ports (interfaces §8)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, final

from checked_line.link import CheckedLink
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemSeen
from contracts.internal.fetch import FetchError, FetchRequest, FetchResult
from persistence.ports import Outbox, TransactionScope, WaitingWork
from primitives.result import Result
from sourcing.domain.items import EntryRefusal, Evidence, PageSaid
from sourcing.domain.sources import SourceConfig


class SourceList(Protocol):
    """The install's source list, parsed and checked at start (a bad entry stops the start with its line)."""

    def all(self) -> Sequence[SourceConfig]: ...

    def get(self, source_id: SourceId) -> SourceConfig | None:
        """``None`` for a source removed from the list since its events were written."""
        ...


class FetcherPort(Protocol):
    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        """One outside fetch. Raises ``primitives.errors.Unavailable("fetcher")`` when the Fetcher itself fails."""
        ...


@final
@dataclass(frozen=True, slots=True)
class ReadSucceeded:
    accepted: int
    refused: Mapping[EntryRefusal, int]


@final
@dataclass(frozen=True, slots=True)
class ReadFailed:
    error: FetchError


class ReadRepository(Protocol):
    async def status(self, read_id: ReadId) -> Literal["new", "held"]:
        """``held`` once a read with this natural key is recorded (no fetch, no event: rule 6)."""
        ...

    async def record(
        self, read_id: ReadId, source_id: SourceId, outcome: ReadSucceeded | ReadFailed
    ) -> Literal["recorded", "held"]:
        """Insert once per ``read_id``."""
        ...


@final
@dataclass(frozen=True, slots=True)
class StoredItem:
    item_id: ItemId
    link: CheckedLink
    source_id: SourceId
    publisher: Host


@final
@dataclass(frozen=True, slots=True)
class HeldArticle:
    """An item with the evidence held for it, and when that evidence was saved."""

    item: StoredItem
    evidence: Evidence
    saved_at: datetime


class ItemRepository(Protocol):
    async def find(self, item_id: ItemId) -> StoredItem | None:
        """``None`` for an item not held, or held with a link that no longer passes its check (logged, counted)."""
        ...

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "returned", "again", "held"]:
        """``first`` creates the item. A known one is ``returned`` when its address may say something new: no source's
        last good read before this one held it, or this source gave it another title last time (by the time a read is
        for, not when it was answered; a read that gives no title does not count). Else it is there ``again``.
        ``held``: the ``(itemId, readId)`` natural key is already stored by another event (no event: rule 6)."""
        ...

    async def take_over(self, item_id: ItemId, source_id: SourceId) -> None:
        """The item is this source's from now on, and so is its waiting work, if it has any."""
        ...

    async def save_evidence(self, item_id: ItemId, page: PageSaid) -> Evidence | None:
        """Keeps, and answers, what ``sourcing.domain.items.revision_of`` makes of ``page`` and the titles in the
        item's sightings; ``None``: the address says nothing different."""
        ...

    async def held_articles(self, *, since: datetime, after: ItemId | None, limit: int) -> Sequence[HeldArticle]:
        """At most ``limit`` items whose evidence was saved at or after ``since``, in item id order, from the first
        after ``after``. An item whose stored link no longer passes its check is left out (logged, counted)."""
        ...


class SourcingScope(TransactionScope, Protocol):
    @property
    def reads(self) -> ReadRepository: ...

    @property
    def items(self) -> ItemRepository: ...

    @property
    def waiting(self) -> WaitingWork: ...

    @property
    def outbox(self) -> Outbox: ...
