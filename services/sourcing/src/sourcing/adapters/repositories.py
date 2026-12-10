"""SQLAlchemy repositories and the transaction scope for Sourcing."""

from datetime import datetime
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId, ReadId, SourceId
from contracts.internal.events import ItemSeen
from persistence.ports import StoredReplies, WaitingWork
from sourcing.ports import EvidenceChanged, EvidenceSame, ReadFailed, ReadSucceeded, StoredItem


class SqlReadRepository:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def status(self, read_id: ReadId) -> Literal["new", "held"]:
        raise NotImplementedError

    async def record(
        self, read_id: ReadId, source_id: SourceId, outcome: ReadSucceeded | ReadFailed
    ) -> Literal["recorded", "held"]:
        raise NotImplementedError


class SqlItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        raise NotImplementedError

    async def find(self, item_id: ItemId) -> StoredItem | None:
        raise NotImplementedError

    async def add_sighting(self, sighting: ItemSeen) -> Literal["first", "again", "held"]:
        raise NotImplementedError

    async def save_evidence(
        self, item_id: ItemId, *, title: UntrustedText, text: UntrustedText, readable: bool, fetched_at: datetime
    ) -> EvidenceChanged | EvidenceSame:
        raise NotImplementedError


class SqlSourcingScope:
    """Satisfies ``sourcing.ports.SourcingScope`` on one session."""

    def __init__(self, session: AsyncSession, *, waiting_max_attempts: int) -> None:
        raise NotImplementedError

    @property
    def replies(self) -> StoredReplies:
        raise NotImplementedError

    @property
    def reads(self) -> SqlReadRepository:
        raise NotImplementedError

    @property
    def items(self) -> SqlItemRepository:
        raise NotImplementedError

    @property
    def waiting(self) -> WaitingWork:
        raise NotImplementedError
