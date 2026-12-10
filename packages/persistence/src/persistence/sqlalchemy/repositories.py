"""SQLAlchemy implementations of the shared repositories, bound to one session (one transaction)."""

from collections.abc import Sequence
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import EventId
from contracts.protocol import LogicalTopic, RenderedReply
from persistence.ports import Parked, ParkResult, Trigger
from persistence.sqlalchemy.tables import SharedTables


class SqlStoredReplies:
    """Satisfies ``persistence.ports.StoredReplies``."""

    def __init__(self, session: AsyncSession, tables: SharedTables) -> None:
        raise NotImplementedError

    async def get(self, event_id: EventId) -> RenderedReply | None:
        raise NotImplementedError

    async def put(self, event_id: EventId, reply: RenderedReply) -> None:
        raise NotImplementedError


class SqlWaitingWork:
    """Satisfies ``persistence.ports.WaitingWork``; ``max_attempts`` is the install's bound."""

    def __init__(self, session: AsyncSession, tables: SharedTables, *, max_attempts: int) -> None:
        raise NotImplementedError

    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        raise NotImplementedError

    async def due(self, trigger: Trigger) -> Sequence[Parked]:
        raise NotImplementedError

    async def done(self, subject: str) -> None:
        raise NotImplementedError


class SqlReplayAsks:
    """Satisfies ``persistence.ports.ReplayAsks`` (S4, which also adds its table to ``SharedTables``)."""

    def __init__(self, session: AsyncSession, tables: SharedTables) -> None:
        raise NotImplementedError

    async def pending(self) -> Sequence[tuple[LogicalTopic, Literal["empty-copy", "operator"]]]:
        raise NotImplementedError

    async def request(self, topic: LogicalTopic, reason: Literal["empty-copy", "operator"]) -> None:
        raise NotImplementedError

    async def sent(self, topic: LogicalTopic) -> None:
        raise NotImplementedError
