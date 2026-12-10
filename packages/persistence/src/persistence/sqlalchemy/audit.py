"""Audit columns, stamped once by a session flush hook from the transaction's actor (never by a repository)."""

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

ACTOR_KEY = "actor"
"""``Session.info`` key holding the ``persistence.ports.Actor`` for the open transaction (set by the unit of work)."""


class AuditMixin:
    """Mixed into every mapped class. ``created_*`` set on insert; ``updated_*`` on insert and every update."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str] = mapped_column(String(200))


def install_audit_stamping(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Register the ``before_flush`` hook on the factory's sync session class. A flush with no actor raises."""
    raise NotImplementedError
