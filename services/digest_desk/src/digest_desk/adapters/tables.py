"""Digest desk's tables (Alembic revisions under ``digest_desk/migrations``). Every mapped class mixes in
``AuditMixin``.

``articles`` (item_id pk: the newest revision as read, whether chunks are due, the last digest told) · ``chunks``
((item_id, key) pk: a chunk's facts, stated or verified, and the models pinned when kept) · the shared tables."""

from datetime import datetime
from typing import Any, Final

from sqlalchemy import BigInteger, DateTime, Index, MetaData, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.tables import SharedTables, add_shared_tables


class DigestDeskBase(DeclarativeBase):
    metadata = MetaData()


SHARED: Final[SharedTables] = add_shared_tables(DigestDeskBase.metadata)


class ArticleRow(DigestDeskBase, AuditMixin):
    """An item's newest article revision, and the last digest told for it."""

    __tablename__ = "articles"
    __table_args__ = (Index("ix_articles_due_read_at", "read_at", postgresql_where="due"),)

    item_id: Mapped[str] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    article: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """The ``ArticleRendered`` payload."""
    due: Mapped[bool]
    attempts: Mapped[int]
    told: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """The last ``ArticleDigest`` told."""


class ChunkRow(DigestDeskBase, AuditMixin):
    """One chunk of an item's newest revision: its facts as stated, or once verified those that hold."""

    __tablename__ = "chunks"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    made_by: Mapped[str] = mapped_column(String(128))
    verified: Mapped[bool]
    facts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
