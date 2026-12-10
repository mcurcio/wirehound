"""Story desk's tables (``story_desk/migrations``), all with audit columns: ``held_sightings`` ((item_id, read_id)
pk) · ``held_evidence`` (item_id pk, version: the evidence's revision) · ``stories`` (story_id pk, version, headline,
lead, first/last seen) · ``members`` (item_id pk, story_id) · ``story_vectors`` (story_id pk, vector, model) and
``index_mark`` (S2) · the shared tables."""

from datetime import datetime
from typing import Any, ClassVar, Final
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, MetaData
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.tables import SharedTables, add_shared_tables
from persistence.sqlalchemy.upsert import VersionedMixin


class StoryDeskBase(DeclarativeBase):
    metadata = MetaData()
    type_annotation_map: ClassVar = {datetime: DateTime(timezone=True)}


SHARED: Final[SharedTables] = add_shared_tables(StoryDeskBase.metadata)


class HeldSightingRow(StoryDeskBase, AuditMixin):
    __tablename__ = "held_sightings"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    read_id: Mapped[str] = mapped_column(primary_key=True)
    link: Mapped[str]
    source_id: Mapped[str]
    publisher: Mapped[str]
    sighted_at: Mapped[datetime]
    published_at: Mapped[datetime | None]


class HeldEvidenceRow(StoryDeskBase, AuditMixin, VersionedMixin):
    """A copy of Sourcing's state; ``version`` is the evidence's ``revision``."""

    __tablename__ = "held_evidence"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str]
    text: Mapped[str]
    readable: Mapped[bool]
    fetched_at: Mapped[datetime]


class MemberRow(StoryDeskBase, AuditMixin):
    """``item_id`` alone is the key: an item belongs to one story."""

    __tablename__ = "members"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"), index=True)
    source_id: Mapped[str]
    publisher: Mapped[str]


class StoryRow(StoryDeskBase, AuditMixin):
    __tablename__ = "stories"

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int]
    follows: Mapped[UUID | None]
    headline: Mapped[str]
    lead: Mapped[dict[str, Any]] = mapped_column(JSONB)
    lead_item_id: Mapped[str]
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    members: Mapped[list[MemberRow]] = relationship(
        lazy="selectin", order_by=lambda: (MemberRow.created_at, MemberRow.item_id)
    )
