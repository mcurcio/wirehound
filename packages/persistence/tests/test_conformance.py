"""Every persistence port against the in-memory adapter and against Postgres: the same tests, so a service tested on
the first behaves the same on the second."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol
from uuid import UUID

import pytest
from sqlalchemy import MetaData, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from contracts.ids import EventId
from contracts.protocol import RenderedReply
from persistence.ports import (
    Actor,
    CommandCause,
    EventCause,
    ReplyAlreadyStored,
    StoredReplies,
    Trigger,
    UnitOfWork,
    UpsertResult,
    WaitingWork,
)
from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.tables import SharedTables, add_shared_tables
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.sqlalchemy.upsert import VersionedMixin, upsert_if_newer
from persistence.testing import memory
from persistence.testing.postgres import fresh_database
from primitives.errors import Unavailable

pytestmark = pytest.mark.anyio

EVENT = EventId(UUID("01890000-0000-7000-8000-000000000001"))
FIRST = Actor("sourcing", EventCause(EVENT))
SECOND = Actor("sourcing", CommandCause("migrate"))
TRIGGER = Trigger("the-next-read")
MAX_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class Copy:
    version: int
    text: str


@dataclass(frozen=True, slots=True)
class Audit:
    created_at: datetime
    created_by: str
    updated_at: datetime
    updated_by: str


class Copies(Protocol):
    """A service's own repository: a versioned copy, also written the plain way (one add, one change)."""

    async def add(self, key: str, copy: Copy) -> None: ...

    async def edit(self, key: str, text: str) -> None: ...

    async def upsert(self, key: str, copy: Copy) -> UpsertResult: ...

    async def get(self, key: str) -> Copy | None: ...

    async def audit(self, key: str) -> Audit: ...


class Scope(Protocol):
    @property
    def replies(self) -> StoredReplies: ...

    @property
    def waiting(self) -> WaitingWork: ...

    @property
    def copies(self) -> Copies: ...


@dataclass(frozen=True, slots=True)
class Adapter:
    units: UnitOfWork[Scope]
    unreachable: UnitOfWork[Scope]
    pass_time: Callable[[], None]
    """Time moves on between two writes."""


@dataclass(frozen=True, slots=True)
class ScopeOf:
    replies: StoredReplies
    waiting: WaitingWork
    copies: Copies


COPIES: Final = memory.Table[str, Copy]("copies")


class MemoryCopies:
    def __init__(self, transaction: memory.MemoryTransaction) -> None:
        self._copies = transaction.rows(COPIES)

    async def add(self, key: str, copy: Copy) -> None:
        self._copies.insert(key, copy)

    async def edit(self, key: str, text: str) -> None:
        held = self._copies.get(key)
        assert held is not None
        self._copies.put(key, Copy(held.version, text))

    async def upsert(self, key: str, copy: Copy) -> UpsertResult:
        return memory.upsert_if_newer(self._copies, key, copy)

    async def get(self, key: str) -> Copy | None:
        return self._copies.get(key)

    async def audit(self, key: str) -> Audit:
        held = self._copies.stamped(key)
        assert held is not None
        return Audit(held.created_at, held.created_by, held.updated_at, held.updated_by)


def memory_scope(transaction: memory.MemoryTransaction) -> Scope:
    return ScopeOf(
        replies=memory.InMemoryStoredReplies(transaction),
        waiting=memory.InMemoryWaitingWork(transaction, max_attempts=MAX_ATTEMPTS),
        copies=MemoryCopies(transaction),
    )


@asynccontextmanager
async def in_memory() -> AsyncIterator[Adapter]:
    clock = memory.ManualClock(datetime(2026, 1, 2, 3, 4, tzinfo=UTC))
    down = memory.MemoryDatabase(clock)
    down.available = False
    yield Adapter(
        units=memory.InMemoryUnitOfWork(memory.MemoryDatabase(clock), memory_scope),
        unreachable=memory.InMemoryUnitOfWork(down, memory_scope),
        pass_time=lambda: clock.advance(timedelta(seconds=1)),
    )


class Base(DeclarativeBase):
    metadata = MetaData()


SHARED: SharedTables = add_shared_tables(Base.metadata)


class CopyRow(Base, AuditMixin, VersionedMixin):
    __tablename__ = "copies"
    key: Mapped[str] = mapped_column(primary_key=True)
    text: Mapped[str]


class SqlCopies:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, key: str, copy: Copy) -> None:
        self._session.add(CopyRow(key=key, version=copy.version, text=copy.text))

    async def edit(self, key: str, text: str) -> None:
        (await self._session.get_one(CopyRow, key)).text = text

    async def upsert(self, key: str, copy: Copy) -> UpsertResult:
        return await upsert_if_newer(self._session, CopyRow(key=key, version=copy.version, text=copy.text))

    async def get(self, key: str) -> Copy | None:
        row = (await self._session.execute(select(CopyRow.version, CopyRow.text).filter_by(key=key))).one_or_none()
        return None if row is None else Copy(row.version, row.text)

    async def audit(self, key: str) -> Audit:
        stamps = select(CopyRow.created_at, CopyRow.created_by, CopyRow.updated_at, CopyRow.updated_by)
        return Audit(*(await self._session.execute(stamps.filter_by(key=key))).one())


def sql_scope(session: AsyncSession) -> Scope:
    return ScopeOf(
        replies=SqlStoredReplies(session, SHARED),
        waiting=SqlWaitingWork(session, SHARED, max_attempts=MAX_ATTEMPTS),
        copies=SqlCopies(session),
    )


@asynccontextmanager
async def on_postgres() -> AsyncIterator[Adapter]:
    with fresh_database() as url:
        database, nowhere = connect(url), connect(type(url)("postgresql+psycopg://nobody@127.0.0.1:1/none"))
        await _create_tables(database)
        yield Adapter(
            units=SqlUnitOfWork(database, sql_scope),
            unreachable=SqlUnitOfWork(nowhere, sql_scope),
            pass_time=lambda: None,
        )
        await database.dispose()


async def _create_tables(database: Database) -> None:
    async with database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


@pytest.fixture(params=[in_memory, on_postgres], ids=["memory", "postgres"])
async def adapter(request: pytest.FixtureRequest) -> AsyncIterator[Adapter]:
    param: Any = request.param
    async with param() as made:
        yield made


async def run[T](adapter: Adapter, work: Callable[[Scope], Awaitable[T]], actor: Actor = FIRST) -> T:
    answer = await adapter.units.run(actor, work)
    adapter.pass_time()
    return answer


# --- StoredReplies


async def test_a_reply_is_returned_byte_for_byte(adapter: Adapter) -> None:
    reply = RenderedReply(b'{"status": 200,\n "emit":[]}\x00\xff')
    assert await run(adapter, lambda scope: scope.replies.get(EVENT)) is None
    await run(adapter, lambda scope: scope.replies.put(EVENT, reply))
    assert await run(adapter, lambda scope: scope.replies.get(EVENT)) == reply


async def test_a_second_reply_rolls_back_its_whole_transaction(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.replies.put(EVENT, RenderedReply(b"first")))

    async def again(scope: Scope) -> None:
        await scope.copies.add("k", Copy(1, "work of the repeat"))
        await scope.replies.put(EVENT, RenderedReply(b"second"))

    with pytest.raises(ReplyAlreadyStored):
        await run(adapter, again)
    assert await run(adapter, lambda scope: scope.replies.get(EVENT)) == b"first"
    assert await run(adapter, lambda scope: scope.copies.get("k")) is None


async def test_two_replies_at_once_commit_one(adapter: Adapter) -> None:
    both_open = asyncio.Barrier(2)

    async def handle(text: bytes) -> bytes:
        async def work(scope: Scope) -> bytes:
            await scope.replies.get(EVENT)
            await both_open.wait()
            await scope.replies.put(EVENT, RenderedReply(text))
            return text

        return await adapter.units.run(FIRST, work)

    answers = await asyncio.gather(handle(b"one"), handle(b"two"), return_exceptions=True)
    committed = [answer for answer in answers if isinstance(answer, bytes)]
    assert len(committed) == 1
    assert [type(answer) for answer in answers if isinstance(answer, Exception)] == [ReplyAlreadyStored]
    assert await run(adapter, lambda scope: scope.replies.get(EVENT)) == committed[0]


# --- UnitOfWork


async def test_a_failure_commits_nothing(adapter: Adapter) -> None:
    async def fail(scope: Scope) -> None:
        await scope.copies.add("k", Copy(1, "a"))
        assert await scope.copies.get("k") == Copy(1, "a"), "a transaction sees its own writes"
        await scope.waiting.park("s", "timeout", TRIGGER)
        raise LookupError

    with pytest.raises(LookupError):
        await run(adapter, fail)
    assert await run(adapter, lambda scope: scope.copies.get("k")) is None
    assert await run(adapter, lambda scope: scope.waiting.due(TRIGGER)) == []


async def test_an_unreachable_database_is_unavailable(adapter: Adapter) -> None:
    with pytest.raises(Unavailable) as raised:
        await adapter.unreachable.run(FIRST, lambda scope: scope.replies.get(EVENT))
    assert raised.value.dependency == "database"


async def test_audit_fields_come_from_the_actor(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.copies.add("k", Copy(1, "a")), FIRST)
    made = await run(adapter, lambda scope: scope.copies.audit("k"))
    assert made.created_by == made.updated_by == f"sourcing/event:{EVENT}"
    assert made.created_at == made.updated_at
    assert made.created_at.tzinfo is not None

    await run(adapter, lambda scope: scope.copies.edit("k", "b"), SECOND)
    changed = await run(adapter, lambda scope: scope.copies.audit("k"))
    assert (changed.created_at, changed.created_by) == (made.created_at, made.created_by)
    assert changed.updated_by == "sourcing/command:migrate"
    assert changed.updated_at > made.updated_at


async def test_one_subjects_transactions_never_interleave(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.copies.add("counter", Copy(0, "")))

    async def count(scope: Scope) -> None:
        held = await scope.copies.get("counter")
        assert held is not None
        await asyncio.sleep(0.01)  # every other transaction would read the same version here
        assert await scope.copies.upsert("counter", Copy(held.version + 1, "")) == "applied"

    await asyncio.gather(*(adapter.units.run(FIRST, count, subject="one") for _ in range(8)))
    assert await run(adapter, lambda scope: scope.copies.get("counter")) == Copy(8, "")


async def test_different_subjects_run_at_the_same_time(adapter: Adapter) -> None:
    both_open = asyncio.Barrier(2)

    async def meet(scope: Scope) -> None:
        await scope.copies.get("k")
        await both_open.wait()

    async with asyncio.timeout(10):
        await asyncio.gather(*(adapter.units.run(FIRST, meet, subject=subject) for subject in ("one", "two")))


async def test_a_failure_releases_the_subject(adapter: Adapter) -> None:
    async def fail(scope: Scope) -> None:
        raise LookupError

    with pytest.raises(LookupError):
        await adapter.units.run(FIRST, fail, subject="one")
    async with asyncio.timeout(10):
        assert await adapter.units.run(FIRST, lambda scope: scope.copies.get("k"), subject="one") is None


# --- upsert_if_newer


@pytest.mark.parametrize(
    ("offered", "answer", "held"),
    [
        (Copy(3, "new"), "applied", Copy(3, "new")),
        (Copy(2, "repeat"), "stale", Copy(2, "held")),
        (Copy(1, "late"), "stale", Copy(2, "held")),
    ],
    ids=["newer", "equal", "older"],
)
async def test_a_copy_keeps_the_highest_version(adapter: Adapter, offered: Copy, answer: str, held: Copy) -> None:
    assert await run(adapter, lambda scope: scope.copies.upsert("k", Copy(2, "held"))) == "applied"
    before = await run(adapter, lambda scope: scope.copies.audit("k"))
    assert before.created_by == before.updated_by == FIRST.label()

    assert await run(adapter, lambda scope: scope.copies.upsert("k", offered), SECOND) == answer
    assert await run(adapter, lambda scope: scope.copies.get("k")) == held
    after = await run(adapter, lambda scope: scope.copies.audit("k"))
    assert (after.created_at, after.created_by) == (before.created_at, before.created_by)
    if answer == "stale":
        assert after == before
    else:
        assert after.updated_by == SECOND.label()
        assert after.updated_at > before.updated_at


# --- WaitingWork


async def test_parked_work_is_due_on_its_trigger_only(adapter: Adapter) -> None:
    assert await run(adapter, lambda scope: scope.waiting.park("b", "timeout", TRIGGER)) == "parked"
    assert await run(adapter, lambda scope: scope.waiting.park("a", "too-large", TRIGGER)) == "parked"
    await run(adapter, lambda scope: scope.waiting.park("c", "timeout", Trigger("another")))

    due = await run(adapter, lambda scope: scope.waiting.due(TRIGGER))
    assert [(work.subject, work.reason, work.trigger, work.attempts) for work in due] == [
        ("b", "timeout", TRIGGER, 1),
        ("a", "too-large", TRIGGER, 1),
    ], "oldest first"
    assert due[0].parked_at < due[1].parked_at


async def test_done_work_is_gone(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER))
    await run(adapter, lambda scope: scope.waiting.done("a"))
    await run(adapter, lambda scope: scope.waiting.done("never-parked"))
    assert await run(adapter, lambda scope: scope.waiting.due(TRIGGER)) == []


async def test_parking_again_keeps_the_attempts_and_the_first_time(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER))
    (first,) = await run(adapter, lambda scope: scope.waiting.due(TRIGGER))
    other = Trigger("another")
    assert await run(adapter, lambda scope: scope.waiting.park("a", "too-large", other)) == "parked"
    assert await run(adapter, lambda scope: scope.waiting.due(TRIGGER)) == []
    (second,) = await run(adapter, lambda scope: scope.waiting.due(other))
    assert (second.reason, second.attempts, second.parked_at) == ("too-large", 2, first.parked_at)


async def test_work_is_lost_once_its_attempts_reach_the_bound(adapter: Adapter) -> None:
    for _ in range(MAX_ATTEMPTS):
        assert await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER)) == "parked"
        assert len(await run(adapter, lambda scope: scope.waiting.due(TRIGGER))) == 1
    assert await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER)) == "lost"
    assert await run(adapter, lambda scope: scope.waiting.due(TRIGGER)) == []
    assert await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER)) == "lost"
    await run(adapter, lambda scope: scope.waiting.done("a"))
    assert await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER)) == "parked"


async def test_work_is_never_resumed_past_the_bound(adapter: Adapter) -> None:
    """Its resumed events ended neither done nor parked again."""
    await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER))
    attempts = [len(await run(adapter, lambda scope: scope.waiting.due(TRIGGER))) for _ in range(MAX_ATTEMPTS + 1)]
    assert attempts == [1] * MAX_ATTEMPTS + [0]
    assert await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER)) == "lost"


async def oldest(adapter: Adapter, trigger: Trigger = TRIGGER) -> str | None:
    found = await run(adapter, lambda scope: scope.waiting.oldest(trigger))
    return None if found is None else found.subject


async def test_the_oldest_is_the_one_tried_longest_ago(adapter: Adapter) -> None:
    assert await oldest(adapter) is None
    await run(adapter, lambda scope: scope.waiting.park("c", "timeout", TRIGGER))
    await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER))
    await run(adapter, lambda scope: scope.waiting.park("b", "timeout", TRIGGER))
    await run(adapter, lambda scope: scope.waiting.park("another's", "timeout", Trigger("another")))
    assert [await oldest(adapter), await oldest(adapter)] == ["c", "c"], "asking changes nothing"

    await run(adapter, lambda scope: scope.waiting.park("c", "timeout", TRIGGER))
    assert await oldest(adapter) == "a"
    await run(adapter, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER))
    assert await oldest(adapter) == "b"
    await run(adapter, lambda scope: scope.waiting.done("b"))
    assert await oldest(adapter) == "c", "tried before a"


async def test_parking_counts_no_attempt_however_often(adapter: Adapter) -> None:
    """An outage, however long, loses no work."""
    for _ in range(MAX_ATTEMPTS + 2):
        assert await run(adapter, lambda scope: scope.waiting.park("a", "unavailable", TRIGGER)) == "parked"
        found = await run(adapter, lambda scope: scope.waiting.oldest(TRIGGER))
        assert found is not None
        assert (found.subject, found.reason, found.trigger, found.attempts) == ("a", "unavailable", TRIGGER, 0)


async def test_each_failure_counts_one_attempt_up_to_the_bound(adapter: Adapter) -> None:
    for attempt in range(1, MAX_ATTEMPTS):
        assert await run(adapter, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER)) == "parked"
        found = await run(adapter, lambda scope: scope.waiting.oldest(TRIGGER))
        assert found is not None
        assert (found.reason, found.attempts) == ("malformed", attempt)
        assert await run(adapter, lambda scope: scope.waiting.park("a", "unavailable", TRIGGER)) == "parked"
    assert await run(adapter, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER)) == "lost"
    assert await oldest(adapter) is None
    assert await run(adapter, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER)) == "lost"
    assert await run(adapter, lambda scope: scope.waiting.park("a", "unavailable", TRIGGER)) == "lost"


async def test_a_resumed_attempt_and_a_failure_count_towards_one_bound(adapter: Adapter) -> None:
    await run(adapter, lambda scope: scope.waiting.park("a", "timeout", TRIGGER))
    for _ in range(MAX_ATTEMPTS - 1):
        await run(adapter, lambda scope: scope.waiting.due(TRIGGER))
    assert await run(adapter, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER)) == "lost"


async def test_failures_at_once_are_each_counted(adapter: Adapter) -> None:
    await asyncio.gather(
        *(
            adapter.units.run(FIRST, lambda scope: scope.waiting.failed("a", "malformed", TRIGGER), subject="a")
            for _ in range(MAX_ATTEMPTS)
        )
    )
    assert await oldest(adapter) is None, "lost"
