"""The tables every service's database carries besides its own: stored replies and waiting work."""

from dataclasses import dataclass
from typing import final

from sqlalchemy import Boolean, Column, DateTime, Integer, LargeBinary, MetaData, String, Table, Uuid


@final
@dataclass(frozen=True, slots=True)
class SharedTables:
    stored_replies: Table
    """``event_id`` (uuid, primary key), ``body`` (bytea), ``created_at`` (indexed), ``created_by``.
    Append-only; an operator prunes it (``persistence.sqlalchemy.pruning``)."""
    waiting_work: Table
    """``subject`` (primary key), ``reason``, ``trigger`` (indexed), ``attempts``, ``lost``, audit columns."""


def add_shared_tables(metadata: MetaData) -> SharedTables:
    """Declare the shared tables on a service's metadata (its Alembic revisions then carry them)."""
    return SharedTables(
        stored_replies=Table(
            "stored_replies",
            metadata,
            Column("event_id", Uuid, primary_key=True),
            Column("body", LargeBinary, nullable=False),
            *_stamps("created", index=True),
        ),
        waiting_work=Table(
            "waiting_work",
            metadata,
            Column("subject", String, primary_key=True),
            Column("reason", String, nullable=False),
            Column("trigger", String, nullable=False, index=True),
            Column("attempts", Integer, nullable=False),
            Column("lost", Boolean, nullable=False),
            *_stamps("created"),
            *_stamps("updated"),
        ),
    )


def add_outbox_table(metadata: MetaData) -> Table:
    """Declare the outbox (``persistence.ports.Outbox``) on a service's metadata, for a service that has one:
    ``event_id`` (uuid, primary key: a UUIDv7, so in the order the events were made), ``body`` (bytea, the
    ``OutgoingEvent`` as JSON), ``created_at``, ``created_by``."""
    return Table(
        "outbox",
        metadata,
        Column("event_id", Uuid, primary_key=True),
        Column("body", LargeBinary, nullable=False),
        *_stamps("created"),
    )


def _stamps(prefix: str, *, index: bool | None = None) -> tuple[Column[object], Column[object]]:
    """``<prefix>_at`` and ``<prefix>_by`` as ``audit.AuditMixin`` types them, for a table with no mapped class."""
    return (
        Column(f"{prefix}_at", DateTime(timezone=True), nullable=False, index=index),
        Column(f"{prefix}_by", String(200), nullable=False),
    )
