"""Sourcing's tables (Alembic revisions under ``sourcing/migrations``). Every mapped class mixes in ``AuditMixin``.

``reads`` (read_id pk, source_id, outcome, accepted, refused counts) · ``items`` (item_id pk, link unique, source_id,
publisher) · ``sightings`` ((item_id, read_id) pk, title, excerpt) · ``evidence`` (item_id pk, revision, title, text,
readable, image, refuses, title_since, source_titles) · ``outbox`` · the shared tables."""

from datetime import datetime
from typing import Any, Final

from sqlalchemy import DateTime, ForeignKey, Index, MetaData, Table, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.tables import SharedTables, add_outbox_table, add_shared_tables


class SourcingBase(DeclarativeBase):
    metadata = MetaData()


SHARED: Final[SharedTables] = add_shared_tables(SourcingBase.metadata)
OUTBOX: Final[Table] = add_outbox_table(SourcingBase.metadata)


class ReadRow(SourcingBase, AuditMixin):
    """One read of one source, good or failed."""

    __tablename__ = "reads"
    __table_args__ = (Index("ix_reads_source_id_read_id", "source_id", "read_id"),)
    """For "a good read of this source after that one", asked for each entry of a read."""

    read_id: Mapped[str] = mapped_column(primary_key=True)
    source_id: Mapped[str]
    outcome: Mapped[str]
    """``ok`` or the ``FetchError``'s kind."""
    accepted: Mapped[int]
    refused: Mapped[dict[str, int]] = mapped_column(JSONB)
    """Entries refused, by ``EntryRefusal``."""


class ItemRow(SourcingBase, AuditMixin):
    """One original, by its checked link; ``source_id`` is the source that showed it first, until that one leaves the
    list: then the next that shows it."""

    __tablename__ = "items"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    link: Mapped[str] = mapped_column(unique=True)
    source_id: Mapped[str]
    publisher: Mapped[str]


class SightingRow(SourcingBase, AuditMixin):
    """One item in one read: the natural key of ``ItemSeen``."""

    __tablename__ = "sightings"

    item_id: Mapped[str] = mapped_column(ForeignKey(ItemRow.item_id), primary_key=True)
    read_id: Mapped[str] = mapped_column(primary_key=True)
    source_id: Mapped[str]
    title: Mapped[str] = mapped_column(Text)
    """As this read had it, like ``excerpt``."""
    excerpt: Mapped[str | None] = mapped_column(Text)
    sighted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvidenceRow(SourcingBase, AuditMixin):
    """What an item's address says now; ``revision`` as ``ItemEvidence`` counts it."""

    __tablename__ = "evidence"

    item_id: Mapped[str] = mapped_column(ForeignKey(ItemRow.item_id), primary_key=True)
    revision: Mapped[int]
    title: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    readable: Mapped[bool]
    image: Mapped[str | None] = mapped_column(Text)
    """The preview picture's checked link, from the reading that brought ``text``."""
    refuses: Mapped[list[str]] = mapped_column(JSONB)
    """``PreviewRefusal``s of that same reading."""
    title_since: Mapped[int]
    source_titles: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """What each source calls the item, and since which revision: ``SourceTitle`` as it is sent."""
