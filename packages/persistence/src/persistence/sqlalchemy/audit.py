"""Audit columns, stamped once by session hooks from the transaction's actor (never by a repository).

Both ways a session writes are covered: mapped objects at flush, and ``insert``/``update`` statements run through
``session.execute`` (natural-key inserts, ``ON CONFLICT``). The time is the database's own, so every pod agrees."""

from datetime import datetime

from sqlalchemy import DateTime, Insert, String, Table, Update, event, func
from sqlalchemy.dialects.postgresql import Insert as PostgresInsert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, ORMExecuteState, Session, UOWTransaction, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from persistence.ports import Actor

ACTOR_KEY = "actor"
"""``Session.info`` key holding the ``persistence.ports.Actor`` for the open transaction (set by the unit of work)."""


class AuditMixin:
    """Mixed into every mapped class. ``created_*`` set on insert; ``updated_*`` on insert and every update."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str] = mapped_column(String(200))


class MissingActor(RuntimeError):
    """A write outside ``UnitOfWork.run``: nobody to stamp it with."""

    def __init__(self) -> None:
        super().__init__("a record changed in a session with no actor: write through UnitOfWork.run")


def install_audit_stamping(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Register the ``before_flush`` hook on the factory's sync session class. A flush with no actor raises.

    The factory gets its own session subclass, so another factory's sessions are never hooked."""
    stamped = type("StampedSession", (sessions.kw.get("sync_session_class", Session),), {})
    sessions.configure(sync_session_class=stamped)
    event.listen(stamped, "before_flush", _stamp_objects)
    event.listen(stamped, "do_orm_execute", _stamp_statement)


def restamped(statement: PostgresInsert) -> dict[str, ColumnElement[object]]:
    """The ``updated_*`` part of an ``ON CONFLICT DO UPDATE`` ``set_``: the stamps the insert arm carries."""
    return {name: statement.excluded[name] for name in ("updated_at", "updated_by")}


def _actor(session: Session) -> str:
    actor = session.info.get(ACTOR_KEY)
    if not isinstance(actor, Actor):
        raise MissingActor
    return actor.label()


def _stamp_objects(session: Session, _context: UOWTransaction, _instances: object) -> None:
    by = _actor(session)
    now = func.statement_timestamp()
    for row in session.new:
        if isinstance(row, AuditMixin):
            row.created_at = row.updated_at = now
            row.created_by = row.updated_by = by
    for row in session.dirty:
        if isinstance(row, AuditMixin) and session.is_modified(row):
            row.updated_at = now
            row.updated_by = by


def _stamp_statement(state: ORMExecuteState) -> None:
    statement = state.statement
    if not isinstance(statement, Insert | Update) or not isinstance(statement.table, Table):
        return
    wanted = ("created", "updated") if isinstance(statement, Insert) else ("updated",)
    stamped = [prefix for prefix in wanted if f"{prefix}_by" in statement.table.c]
    if not stamped:
        return
    by = _actor(state.session)
    stamps: dict[str, object] = {}
    for prefix in stamped:
        stamps |= {f"{prefix}_at": func.statement_timestamp(), f"{prefix}_by": by}
    state.statement = statement.values(stamps)
