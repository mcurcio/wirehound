"""What only the Postgres adapter has: statement stamping, lost connections, migrations and the waiting-work gauges."""

import asyncio
import math
import sys
from asyncio.subprocess import PIPE
from collections.abc import AsyncIterator
from datetime import timedelta
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import LargeBinary, MetaData, create_engine, func, insert, inspect, literal, select, text, update
from sqlalchemy.dialects.postgresql import insert as upserting
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from contracts.ids import EventId
from contracts.protocol import RenderedReply
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from persistence.ports import Actor, EventCause, Trigger
from persistence.sqlalchemy.audit import ACTOR_KEY, AuditMixin, MissingActor
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.pruning import prune_stored_replies
from persistence.sqlalchemy.repositories import SqlStoredReplies, SqlWaitingWork
from persistence.sqlalchemy.tables import add_shared_tables
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.postgres import fresh_database
from primitives.errors import Unavailable

pytestmark = pytest.mark.anyio

ACTOR = Actor("sourcing", EventCause(EventId(UUID("01890000-0000-7000-8000-000000000001"))))
TRIGGER = Trigger("the-next-read")
UNREACHABLE = SecretStr("postgresql+psycopg://nobody@127.0.0.1:1/none")


class Base(DeclarativeBase):
    metadata = MetaData()


SHARED = add_shared_tables(Base.metadata)


class Note(Base, AuditMixin):
    __tablename__ = "notes"
    key: Mapped[str] = mapped_column(primary_key=True)
    text: Mapped[str]


class Scope:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.replies = SqlStoredReplies(session, SHARED)
        self.waiting = SqlWaitingWork(session, SHARED, max_attempts=1)


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    with fresh_database() as url:
        database = connect(url)
        async with database.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield database
        await database.dispose()


async def test_statements_are_stamped_like_objects(database: Database) -> None:
    units = SqlUnitOfWork(database, Scope)

    async def insert_once(scope: Scope) -> None:
        for note in ("first", "again"):
            await scope.session.execute(upserting(Note).values(key="k", text=note).on_conflict_do_nothing())
        await scope.session.execute(insert(Note), [{"key": "x", "text": "1"}, {"key": "y", "text": "2"}])

    async def change(scope: Scope) -> None:
        await scope.session.execute(update(Note).where(Note.key == "k").values(text="changed"))

    async def read(scope: Scope) -> list[Note]:
        return list((await scope.session.execute(select(Note).order_by(Note.key))).scalars())

    await units.run(ACTOR, insert_once)
    other = Actor("story-desk", ACTOR.cause)
    await units.run(other, change)
    changed, *rest = await units.run(ACTOR, read)
    assert (changed.text, changed.created_by, changed.updated_by) == ("changed", ACTOR.label(), other.label())
    assert changed.updated_at > changed.created_at
    assert [note.updated_by for note in rest] == [ACTOR.label()] * 2


async def test_an_unchanged_object_is_not_stamped(database: Database) -> None:
    async def add(scope: Scope) -> None:
        scope.session.add(Note(key="k", text="same"))

    async def set_the_same(scope: Scope) -> None:
        (await scope.session.get_one(Note, "k")).text = "same"

    async def read(scope: Scope) -> Note:
        return await scope.session.get_one(Note, "k")

    units = SqlUnitOfWork(database, Scope)
    await units.run(ACTOR, add)
    await units.run(Actor("story-desk", ACTOR.cause), set_the_same)
    assert (await units.run(ACTOR, read)).updated_by == ACTOR.label()


async def test_a_write_without_an_actor_raises(database: Database) -> None:
    async with database.sessions() as session:
        session.add(Note(key="k", text="t"))
        with pytest.raises(MissingActor):
            await session.flush()
    async with database.sessions() as session:
        with pytest.raises(MissingActor):
            await session.execute(insert(SHARED.stored_replies).values(event_id=UUID(int=1), body=b""))


async def test_a_connection_lost_part_way_is_unavailable_and_the_next_one_works(database: Database) -> None:
    units = SqlUnitOfWork(database, Scope)

    async def cut(scope: Scope) -> None:
        pid = (await scope.session.execute(select(func.pg_backend_pid()))).scalar_one()
        async with database.engine.connect() as another:
            await another.execute(select(func.pg_terminate_backend(pid)))
        await scope.session.execute(select(1))

    with pytest.raises(Unavailable):
        await units.run(ACTOR, cut)
    assert await units.run(ACTOR, lambda scope: scope.waiting.due(TRIGGER)) == []


async def test_a_refused_value_stays_out_of_the_error(database: Database) -> None:
    async def fail(scope: Scope) -> None:
        await scope.session.execute(
            select(func.convert_from(literal(b"outside text", LargeBinary), "no-such-encoding"))
        )

    with pytest.raises(Exception, match="encoding") as raised:
        await SqlUnitOfWork(database, Scope).run(ACTOR, fail)
    assert "outside text" not in str(raised.value)


async def test_events_resuming_one_trigger_at_once_each_count_an_attempt(database: Database) -> None:
    class Generous(Scope):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            self.waiting = SqlWaitingWork(session, SHARED, max_attempts=50)

    units = SqlUnitOfWork(database, Generous)

    async def park(scope: Generous) -> None:
        for subject in range(40):
            await scope.waiting.park(str(subject * 7919 % 101), "timeout", TRIGGER)

    await units.run(ACTOR, park)
    resumed = await asyncio.gather(
        *(units.run(ACTOR, lambda scope: scope.waiting.due(TRIGGER), subject=str(n)) for n in range(5))
    )
    assert sorted(work[0].attempts for work in resumed) == [1, 2, 3, 4, 5]


ENV = """
from persistence.sqlalchemy.migrations import run_revisions
from sqlalchemy import MetaData
run_revisions(MetaData())
"""
REVISION = """
from alembic import op
import sqlalchemy as sa
revision = "0001"
down_revision = None
def upgrade():
    op.create_table("migrated", sa.Column("id", sa.Integer, primary_key=True))
"""


async def test_migrations_run_to_head_and_again(tmp_path: Path) -> None:
    location = tmp_path / "100% migrations"
    (location / "versions").mkdir(parents=True)
    (location / "env.py").write_text(ENV)
    (location / "versions" / "0001_first.py").write_text(REVISION)
    with fresh_database() as url:
        upgrade_to_head(url, location)
        upgrade_to_head(url, location)
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            assert set(inspect(connection).get_table_names()) == {"alembic_version", "migrated"}
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001"
        engine.dispose()


async def test_two_migrations_at_once_take_turns(tmp_path: Path) -> None:
    (tmp_path / "versions").mkdir()
    (tmp_path / "env.py").write_text(ENV)
    # Long enough that the second run is sure to find the first one's work unfinished.
    slow = REVISION + '    op.execute("SELECT pg_sleep(0.3)")\n'
    (tmp_path / "versions" / "0001_first.py").write_text(slow)
    with fresh_database() as url:
        # Processes, as two jobs are: Alembic's context is one per process.
        command = "import sys; from pathlib import Path; from pydantic import SecretStr;"
        command += "from persistence.sqlalchemy.migrations import upgrade_to_head;"
        command += "upgrade_to_head(SecretStr(sys.stdin.read()), Path(sys.argv[1]))"

        async def migrate() -> tuple[int | None, bytes]:
            run = await asyncio.create_subprocess_exec(sys.executable, "-c", command, tmp_path, stdin=PIPE, stderr=PIPE)
            _, said = await run.communicate(url.get_secret_value().encode())
            return run.returncode, said

        for code, said in await asyncio.gather(*(migrate() for _ in range(3))):
            assert code == 0, said.decode()


async def test_old_replies_are_pruned_and_young_ones_kept(database: Database) -> None:
    old, young = (EventId(UUID(int=number)) for number in (1, 2))
    units = SqlUnitOfWork(database, Scope)
    for event_id in (old, young):
        await units.run(ACTOR, partial(_store, event_id))
    async with database.engine.begin() as connection:
        aged = update(SHARED.stored_replies).where(SHARED.stored_replies.c.event_id == old)
        await connection.execute(aged.values(created_at=func.now() - timedelta(days=8)))

    url = SecretStr(database.engine.url.render_as_string(hide_password=False))
    assert await asyncio.to_thread(prune_stored_replies, url, SHARED, older_than=timedelta(days=9)) == 0
    assert await asyncio.to_thread(prune_stored_replies, url, SHARED, older_than=timedelta(days=7)) == 1
    assert await units.run(ACTOR, lambda scope: scope.replies.get(old)) is None
    assert await units.run(ACTOR, lambda scope: scope.replies.get(young)) == b"{}"


async def _store(event_id: EventId, scope: Scope) -> None:
    await scope.replies.put(event_id, RenderedReply(b"{}"))


async def _scrape(app: FastAPI) -> dict[str, float]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app") as client:
        response = await client.get("/metrics")
    assert response.status_code == 200
    samples = (line.rsplit(" ", 1) for line in response.text.splitlines() if not line.startswith("#"))
    return {name: float(value) for name, value in samples if name.startswith("waiting_work_")}


def _app(database: Database) -> FastAPI:
    app = FastAPI()
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    return app


async def test_waiting_work_appears_on_metrics(database: Database) -> None:
    app = _app(database)
    assert await _scrape(app) == {
        "waiting_work_parked": 0,
        "waiting_work_oldest_age_seconds": 0,
        "waiting_work_lost": 0,
    }

    async def park(scope: Scope) -> None:
        await scope.waiting.park("given-up", "timeout", TRIGGER)
        await scope.waiting.due(TRIGGER)
        assert await scope.waiting.park("given-up", "timeout", TRIGGER) == "lost"
        await scope.waiting.park("a", "timeout", TRIGGER)
        await scope.waiting.park("b", "timeout", TRIGGER)

    elapsed = asyncio.get_running_loop().time
    started = elapsed()
    await SqlUnitOfWork(database, Scope).run(ACTOR, park)
    await asyncio.sleep(0.05)
    figures = await _scrape(app)
    assert (figures["waiting_work_parked"], figures["waiting_work_lost"]) == (2, 1)
    assert 0.05 <= figures["waiting_work_oldest_age_seconds"] <= elapsed() - started


async def test_metrics_are_served_without_the_database() -> None:
    figures = await _scrape(_app(connect(UNREACHABLE)))
    assert len(figures) == 3
    assert all(math.isnan(value) for value in figures.values())


async def test_stamping_is_not_installed_on_other_sessions(database: Database) -> None:
    async with AsyncSession(database.engine) as session:
        assert ACTOR_KEY not in session.info
        await session.execute(select(1))
        session.add(Note(key="k", text="t"))
        with pytest.raises(Exception, match="created_at"):  # the column's own NOT NULL, not our hook
            await session.flush()
