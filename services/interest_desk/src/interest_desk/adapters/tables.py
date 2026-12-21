"""Interest desk's tables (Alembic revisions under ``interest_desk/migrations``). Every mapped class mixes in
``AuditMixin``.

``profiles`` (version pk, body: the ``Profile`` as JSON) · ``feedback`` (id pk, story, reaction, where and when said) ·
``stories`` (story_id pk: what a verdict reads, the last verdict, whether a judgement is due) · the shared tables."""

from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Identity, Index, MetaData, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from persistence.sqlalchemy.audit import AuditMixin
from persistence.sqlalchemy.tables import SharedTables, add_shared_tables


class InterestDeskBase(DeclarativeBase):
    metadata = MetaData()


SHARED: Final[SharedTables] = add_shared_tables(InterestDeskBase.metadata)


class ProfileRow(InterestDeskBase, AuditMixin):
    """One version of the profile; every version is kept."""

    __tablename__ = "profiles"

    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB)


class FeedbackRow(InterestDeskBase, AuditMixin):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    story_id: Mapped[UUID]
    story_version: Mapped[int] = mapped_column(BigInteger)
    reaction: Mapped[str] = mapped_column(String(32))
    said_via: Mapped[str] = mapped_column(String(32))
    said_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StoryRow(InterestDeskBase, AuditMixin):
    """A story as the desk holds it, and its last verdict."""

    __tablename__ = "stories"
    __table_args__ = (Index("ix_stories_told_at", "told_at"),)

    story_id: Mapped[UUID] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(BigInteger)
    told_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    headline: Mapped[str]
    opening: Mapped[list[str]] = mapped_column(JSONB)
    publisher: Mapped[str]
    state: Mapped[str] = mapped_column(String(8))
    """``told`` or ``gone``."""
    verdict_seq: Mapped[int | None] = mapped_column(BigInteger)
    verdict_story_version: Mapped[int | None] = mapped_column(BigInteger)
    verdict_profile_version: Mapped[int | None]
    due: Mapped[bool]
    attempts: Mapped[int]
