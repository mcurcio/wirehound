"""The tables every service's database carries besides its own: stored replies, waiting work (S4 adds replay
asks)."""

from dataclasses import dataclass
from typing import final

from sqlalchemy import MetaData, Table


@final
@dataclass(frozen=True, slots=True)
class SharedTables:
    stored_replies: Table
    """``event_id`` (uuid, primary key), ``body`` (bytea), ``created_at``, ``created_by``. Append-only; pruned after
    the input topic's retention."""
    waiting_work: Table
    """``subject`` (primary key), ``reason``, ``trigger`` (indexed), ``attempts``, ``lost``, audit columns."""


def add_shared_tables(metadata: MetaData) -> SharedTables:
    """Declare the shared tables on a service's metadata (its Alembic revisions then carry them)."""
    raise NotImplementedError
