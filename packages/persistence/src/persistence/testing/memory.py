"""The persistence ports in memory, shaped like the SQLAlchemy adapter so a service's fakes read like its
repositories: ``InMemoryUnitOfWork(database, scope)`` builds the scope on one transaction, and a service's own fake
repository keeps its rows in a :class:`Table` of its own::

    ITEMS: Final = Table[ItemId, StoredItem]("items")

    class MemoryItems:
        def __init__(self, transaction: MemoryTransaction) -> None:
            self._items = transaction.rows(ITEMS)

Held to the same conformance tests as the Postgres adapter: a transaction sees its own writes and what others have
committed, commits all or nothing, stamps audit fields from its actor, and takes the subject lock. Not modelled: row
locks (two open transactions changing one row of different subjects: the last commit wins)."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Hashable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Protocol, cast, final
from uuid import UUID

from contracts.ids import EventId
from contracts.protocol import OutgoingEvent, RenderedReply
from persistence.ports import (
    Actor,
    Parked,
    ParkResult,
    ReplyAlreadyStored,
    TransactionScope,
    Trigger,
    UpsertResult,
)
from primitives.clock import Clock
from primitives.errors import Unavailable


class ManualClock:
    """``primitives.clock.Clock`` standing still until :meth:`advance`; ids count up, each a valid UUIDv7."""

    def __init__(self, start: datetime) -> None:
        self._now = start
        self._minted = 0

    def now(self) -> datetime:
        return self._now

    def new_id(self) -> UUID:
        self._minted += 1
        milliseconds = int(self._now.timestamp() * 1000)
        return UUID(int=milliseconds << 80 | 0x7 << 76 | 0b10 << 62 | self._minted)

    def advance(self, by: timedelta) -> None:
        self._now += by


@final
@dataclass(frozen=True, slots=True, eq=False)
class Table[K: Hashable, R]:
    """Names one table and types its key and row; each instance is its own table. Rows must be immutable: a
    transaction hands out the row itself, and a change made in place could not be rolled back."""

    name: str


@final
@dataclass(frozen=True, slots=True)
class Stamped[R]:
    """A held row with its audit fields."""

    row: R
    created_at: datetime
    created_by: str
    updated_at: datetime
    updated_by: str


class KeyHeld(Exception):
    """An insert met its unique key."""


@final
@dataclass(frozen=True, slots=True)
class _Write:
    """One key's state in an open transaction: ``held`` is ``None`` when deleted; ``conflict`` is set on an insert
    that must still find its key free at commit."""

    held: Stamped[object] | None
    conflict: Exception | None = None


class MemoryDatabase:
    """What is committed. Set :attr:`available` to ``False`` to make every transaction raise ``Unavailable``."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.available = True
        self.committed: defaultdict[Table[Hashable, object], dict[Hashable, Stamped[object]]] = defaultdict(dict)
        self.locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


class MemoryTransaction:
    """One open transaction: its writes, over what is committed."""

    def __init__(self, database: MemoryDatabase, actor: Actor) -> None:
        self._database = database
        self._by = actor.label()
        self._writes: defaultdict[Table[Hashable, object], dict[Hashable, _Write]] = defaultdict(dict)

    def rows[K: Hashable, R](self, table: Table[K, R]) -> "MemoryRows[K, R]":
        """``table`` as this transaction sees it."""
        anonymous = cast("Table[Hashable, object]", table)
        return MemoryRows(
            self._database.committed[anonymous], self._writes[anonymous], self._by, self._database.clock.now
        )

    def commit(self) -> None:
        """Every write or, when an insert's key was committed by another transaction meanwhile, none."""
        for table, writes in self._writes.items():
            for key, write in writes.items():
                if write.conflict is not None and key in self._database.committed[table]:
                    raise write.conflict
        for table, writes in self._writes.items():
            for key, write in writes.items():
                if write.held is None:
                    self._database.committed[table].pop(key, None)
                else:
                    self._database.committed[table][key] = write.held


class MemoryRows[K: Hashable, R]:
    """One table inside one transaction. Writes stamp audit fields; nothing else can."""

    def __init__(
        self,
        committed: dict[Hashable, Stamped[object]],
        writes: dict[Hashable, _Write],
        by: str,
        now: Callable[[], datetime],
    ) -> None:
        self._committed = committed
        self._writes = writes
        self._by = by
        self._now = now

    def get(self, key: K) -> R | None:
        held = self.stamped(key)
        return None if held is None else held.row

    def stamped(self, key: K) -> Stamped[R] | None:
        """The row with its audit fields."""
        write = self._writes.get(key)
        held = self._committed.get(key) if write is None else write.held
        return cast("Stamped[R] | None", held)

    def items(self) -> Iterator[tuple[K, Stamped[R]]]:
        """Every row, in insertion order."""
        for key in list(dict.fromkeys([*self._committed, *self._writes])):
            held = self.stamped(cast("K", key))
            if held is not None:
                yield cast("K", key), held

    def insert(self, key: K, row: R, *, conflict: Exception | None = None) -> None:
        """Add a row whose key must be free, here and again at commit; raises ``conflict`` (:class:`KeyHeld` when
        not given)."""
        refusal = conflict or KeyHeld(key)
        if self.stamped(key) is not None:
            raise refusal
        deleted_here = key in self._committed
        self._write(key, row, None if deleted_here else refusal)

    def put(self, key: K, row: R) -> None:
        """Add or replace a row; ``created_*`` stay those of the first."""
        self._write(key, row, None)

    def delete(self, key: K) -> None:
        self._writes[key] = _Write(held=None)

    def _write(self, key: K, row: R, conflict: Exception | None) -> None:
        now, first, earlier = self._now(), self.stamped(key), self._writes.get(key)
        self._writes[key] = _Write(
            held=Stamped[object](
                row=row,
                created_at=now if first is None else first.created_at,
                created_by=self._by if first is None else first.created_by,
                updated_at=now,
                updated_by=self._by,
            ),
            conflict=conflict or (earlier.conflict if earlier else None),
        )


class InMemoryUnitOfWork[S: TransactionScope]:
    """Satisfies ``persistence.ports.UnitOfWork[S]``. ``scope`` builds the repositories on the transaction."""

    def __init__(self, database: MemoryDatabase, scope: Callable[[MemoryTransaction], S]) -> None:
        self._database = database
        self._scope = scope

    async def run[T](self, actor: Actor, work: Callable[[S], Awaitable[T]], *, subject: str | None = None) -> T:
        if not self._database.available:
            raise Unavailable("database")
        if subject is None:
            return await self._transact(actor, work)
        async with self._database.locks[subject]:
            return await self._transact(actor, work)

    async def _transact[T](self, actor: Actor, work: Callable[[S], Awaitable[T]]) -> T:
        transaction = MemoryTransaction(self._database, actor)
        answer = await work(self._scope(transaction))
        transaction.commit()
        return answer


_REPLIES: Final = Table[EventId, RenderedReply]("stored_replies")


class InMemoryStoredReplies:
    """Satisfies ``persistence.ports.StoredReplies``."""

    def __init__(self, transaction: MemoryTransaction) -> None:
        self._replies = transaction.rows(_REPLIES)

    async def get(self, event_id: EventId) -> RenderedReply | None:
        return self._replies.get(event_id)

    async def put(self, event_id: EventId, reply: RenderedReply) -> None:
        self._replies.insert(event_id, reply, conflict=ReplyAlreadyStored(event_id))


@final
@dataclass(frozen=True, slots=True)
class _Waiting:
    reason: str
    trigger: Trigger
    attempts: int
    lost: bool


_WAITING: Final = Table[str, _Waiting]("waiting_work")


class InMemoryWaitingWork:
    """Satisfies ``persistence.ports.WaitingWork``."""

    def __init__(self, transaction: MemoryTransaction, *, max_attempts: int) -> None:
        if max_attempts < 1:
            raise ValueError("waiting work needs at least one attempt")
        self._waiting = transaction.rows(_WAITING)
        self._max_attempts = max_attempts

    async def park(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        return self._put_back(subject, reason, trigger, counted=0)

    async def failed(self, subject: str, reason: str, trigger: Trigger) -> ParkResult:
        return self._put_back(subject, reason, trigger, counted=1)

    def _put_back(self, subject: str, reason: str, trigger: Trigger, *, counted: int) -> ParkResult:
        held = self._waiting.get(subject)
        attempts = min((0 if held is None else held.attempts) + counted, self._max_attempts)
        lost = (held is not None and held.lost) or attempts >= self._max_attempts
        self._waiting.put(subject, _Waiting(reason=reason, trigger=trigger, attempts=attempts, lost=lost))
        return "lost" if lost else "parked"

    async def oldest(self, trigger: Trigger) -> Parked | None:
        waiting = [
            (held.updated_at, subject, held)
            for subject, held in self._waiting.items()
            if held.row.trigger == trigger and not held.row.lost
        ]
        if not waiting:
            return None
        _, subject, held = min(waiting, key=lambda each: each[:2])
        return Parked(
            subject=subject,
            reason=held.row.reason,
            trigger=trigger,
            attempts=held.row.attempts,
            parked_at=held.created_at,
        )

    async def due(self, trigger: Trigger) -> Sequence[Parked]:
        resumed: list[Parked] = []
        for subject, held in self._waiting.items():
            work = held.row
            if work.trigger != trigger or work.lost:
                continue
            if work.attempts >= self._max_attempts:
                self._waiting.put(subject, replace(work, lost=True))
                continue
            counted = replace(work, attempts=work.attempts + 1)
            self._waiting.put(subject, counted)
            resumed.append(
                Parked(
                    subject=subject,
                    reason=work.reason,
                    trigger=trigger,
                    attempts=counted.attempts,
                    parked_at=held.created_at,
                )
            )
        return sorted(resumed, key=lambda parked: (parked.parked_at, parked.subject))

    async def done(self, subject: str) -> None:
        self._waiting.delete(subject)


_OUTBOX: Final = Table[EventId, OutgoingEvent]("outbox")


class InMemoryOutbox:
    """Satisfies ``persistence.ports.Outbox``."""

    def __init__(self, transaction: MemoryTransaction) -> None:
        self._events = transaction.rows(_OUTBOX)

    async def put(self, events: Sequence[OutgoingEvent]) -> None:
        for event in events:
            if self._events.get(event.envelope.id) is None:
                self._events.put(event.envelope.id, event)

    async def take(self, limit: int) -> Sequence[OutgoingEvent]:
        oldest = sorted(self._events.items(), key=lambda each: each[0])[:limit]
        for event_id, _ in oldest:
            self._events.delete(event_id)
        return tuple(held.row for _, held in oldest)


class Versioned(Protocol):
    """A copy of another service's state, versioned by the owner."""

    @property
    def version(self) -> int: ...


def upsert_if_newer[K: Hashable, R: Versioned](rows: MemoryRows[K, R], key: K, row: R) -> UpsertResult:
    """``persistence.sqlalchemy.upsert.upsert_if_newer`` in memory: ``"stale"`` when the held version is equal or
    higher."""
    held = rows.get(key)
    if held is not None and held.version >= row.version:
        return "stale"
    rows.put(key, row)
    return "applied"
