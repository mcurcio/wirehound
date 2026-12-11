"""Sourcing's ports (interfaces §8)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, final

from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemSeen
from contracts.internal.fetch import FetchError, FetchRequest, FetchResult
from persistence.ports import TransactionScope, WaitingWork
from primitives.result import Result
from sourcing.domain.items import EntryRefusal
from sourcing.domain.sources import SourceConfig


class SourceList(Protocol):
    """The install's source list, parsed and checked at start (a bad entry stops the start with its line)."""

    def due(self, slot: datetime) -> Sequence[SourceConfig]: ...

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
        """Insert once per ``read_id``. S3 adds: also updates the source's health (last good read, failures)."""
        ...


@final
@dataclass(frozen=True, slots=True)
class StoredItem:
    item_id: ItemId
    link: CheckedLink
    source_id: SourceId
    publisher: Host
    evidence_revision: int | None
    """``None`` before any fetch was answered; 0 while the page could not be read."""


@final
@dataclass(frozen=True, slots=True)
class EvidenceChanged:
    revision: int


@final
@dataclass(frozen=True, slots=True)
class EvidenceSame:
    pass


class ItemRepository(Protocol):
    async def find(self, item_id: ItemId) -> StoredItem | None:
        """``None`` for an item not held, or held with a link that no longer passes its check (logged, counted)."""
        ...

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
        """``first`` creates the item; ``again`` a new read of a known item; ``held`` the ``(itemId, readId)``
        natural key is already stored by another event (no event: rule 6)."""
        ...

    async def save_evidence(
        self, item_id: ItemId, *, title: UntrustedText, text: UntrustedText, readable: bool, fetched_at: datetime
    ) -> EvidenceChanged | EvidenceSame:
        """Kept under the revision ``sourcing.domain.items.revision_of`` gives; ``EvidenceSame`` when it gives none."""
        ...


class SourcingScope(TransactionScope, Protocol):
    @property
    def reads(self) -> ReadRepository: ...

    @property
    def items(self) -> ItemRepository: ...

    @property
    def waiting(self) -> WaitingWork: ...
