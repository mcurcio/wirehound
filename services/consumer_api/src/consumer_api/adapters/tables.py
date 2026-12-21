"""Consumer API's tables (``consumer_api/migrations``), with audit columns: ``view_stories`` (story_id pk, version,
headline, summary, lead, the other reports, the story it follows, first seen, told at) · ``gone_stories`` (story_id
pk, version, merged into) · ``story_verdicts`` (story_id pk, version = the verdict's ``seq``, outcome, what it was
judged from, score, matched, reason) · the shared tables."""

from datetime import datetime
from typing import Any, ClassVar, Final
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Float, Index, MetaData, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.tables import SharedTables, add_shared_tables
from persistence.sqlalchemy.upsert import VersionedMixin


class ConsumerApiBase(DeclarativeBase):
    metadata = MetaData()
    type_annotation_map: ClassVar = {datetime: DateTime(timezone=True)}


SHARED: Final[SharedTables] = add_shared_tables(ConsumerApiBase.metadata)


class ViewStoryRow(ConsumerApiBase, AuditMixin, VersionedMixin):
    """A copy of Story desk's state. ``version`` holds the story's ``revision``: the counter its owner writes once per
    record, which is what a copy orders by (a quiet join is a new record of the same told version)."""

    __tablename__ = "view_stories"
    __table_args__ = (Index("ix_view_stories_told_at_story_id", "told_at", "story_id"),)

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    headline: Mapped[str]
    lead: Mapped[dict[str, Any]] = mapped_column(JSONB)
    first_seen: Mapped[datetime] = mapped_column(index=True)
    follows: Mapped[UUID | None]
    """No foreign key: the story it names can arrive later."""
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    """``contracts.published.Summary`` as it is sent; ``NULL`` for none."""
    folded_in: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    """Each other report: ``{"link", "publisher"}``, in member order."""
    told_at: Mapped[datetime]
    """``StoryChanged.told_at``: the entry's ``updated``."""
    pictures: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """``contracts.published.StoryPicture`` each, as sent, in order."""


class GoneStoryRow(ConsumerApiBase, AuditMixin, VersionedMixin):
    """A story that is no more (``StoryGone``), kept so that an older record of it, arriving late, does not bring it
    back. ``version`` holds the ``StoryGone.revision``."""

    __tablename__ = "gone_stories"

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    merged_into: Mapped[UUID | None]
    """The story that took its members; no foreign key, as for ``follows``."""


class VerdictRow(ConsumerApiBase, AuditMixin, VersionedMixin):
    """The Interest desk's latest verdict on a story (``StoryJudged``). ``version`` holds its ``seq``."""

    __tablename__ = "story_verdicts"

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    """No foreign key: a verdict can arrive before its story."""
    outcome: Mapped[str] = mapped_column(String(16))
    """``kept``, ``dropped`` or ``gone``."""
    story_version: Mapped[int] = mapped_column(BigInteger)
    profile_version: Mapped[int] = mapped_column(BigInteger)
    score: Mapped[float] = mapped_column(Float)
    matched: Mapped[list[str]] = mapped_column(JSONB)
    reason: Mapped[str | None]
    judged_at: Mapped[datetime]
