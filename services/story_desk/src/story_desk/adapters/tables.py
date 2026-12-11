"""Story desk's tables (``story_desk/migrations``), all with audit columns: ``held_sightings`` ((item_id, read_id)
pk) · ``held_evidence`` (item_id pk, version: the evidence's revision, source_titles, title, title_since, text,
readable) · ``stories`` (story_id pk, version, headline, summary, lead, versions: a list
per title, first/last seen) · ``members`` ((story_id,
item_id) pk, (item_id, revision) unique, readable, link) · ``story_vectors`` (story_id pk, vector, model) ·
``model_answers`` (one record) · the shared tables."""

from datetime import datetime
from typing import Any, ClassVar, Final
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import BigInteger, DateTime, ForeignKey, MetaData, UniqueConstraint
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
    title: Mapped[str]
    excerpt: Mapped[str | None]
    sighted_at: Mapped[datetime]
    published_at: Mapped[datetime | None]


class HeldEvidenceRow(StoryDeskBase, AuditMixin, VersionedMixin):
    """A copy of Sourcing's state; ``version`` is the evidence's ``revision``."""

    __tablename__ = "held_evidence"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    source_titles: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """``SourceTitle`` as it was sent."""
    title: Mapped[str]
    title_since: Mapped[int]
    text: Mapped[str]
    readable: Mapped[bool]


class MemberRow(StoryDeskBase, AuditMixin):
    """An item's place in a story. What its address said (``item_id``, ``revision``) belongs to one story, so nothing
    is placed twice; an item whose address changed for good has a row in the story that follows too."""

    __tablename__ = "members"
    __table_args__ = (UniqueConstraint("item_id", "revision", name="uq_members_item_id_revision"),)

    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"), primary_key=True)
    item_id: Mapped[str] = mapped_column(primary_key=True)
    revision: Mapped[int]
    """The newest of the item this story holds; ``readable``: whether that was a text."""
    readable: Mapped[bool]
    source_id: Mapped[str]
    publisher: Mapped[str]
    link: Mapped[str]


class StoryRow(StoryDeskBase, AuditMixin):
    __tablename__ = "stories"

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger)
    follows: Mapped[UUID | None]
    headline: Mapped[str]
    summary: Mapped[list[str]] = mapped_column(JSONB)
    lead: Mapped[dict[str, Any]] = mapped_column(JSONB)
    lead_item_id: Mapped[str]
    versions: Mapped[list[list[str]]] = mapped_column(JSONB)
    """``story_desk.domain.versions``: a list for each title, never one merged list."""
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    members: Mapped[list[MemberRow]] = relationship(
        lazy="selectin", order_by=lambda: (MemberRow.created_at, MemberRow.item_id)
    )


class StoryVectorRow(StoryDeskBase, AuditMixin):
    """What a story is compared by. Only vectors of one model can be compared, so each names its own; their length is
    the model's, so the column has none."""

    __tablename__ = "story_vectors"

    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"), primary_key=True)
    vector: Mapped[list[float]] = mapped_column(VECTOR())
    model: Mapped[str]


class ModelAnswersRow(StoryDeskBase, AuditMixin):
    """One record: ``updated_at`` is when the models last placed an item, ``updated_by`` the event they did it for."""

    __tablename__ = "model_answers"

    name: Mapped[str] = mapped_column(primary_key=True)
