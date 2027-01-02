"""Story desk's tables (``story_desk/migrations``), all with audit columns. Revision 0002 (redone for sameness) empties
``members`` and ``stories`` (an S1 story has no description) and makes the rest:

- ``held_sightings``, ``held_evidence``: Story desk's copy of ``items`` (S1; revision 0003 adds the evidence's picture
  and refusals).
- ``kept_verdicts`` (revision 0005): the judge's paid answer about an item revision not placed yet.
- ``stories``: + ``summary``, ``description`` (the judge's ``StoryDescription``), ``lead_reading`` (a
  ``ReportReading``); no ``versions``. Revision 0003 makes ``summary`` a ``Summary`` or ``NULL``.
- ``members``: one row per item a story holds, at the newest revision placed in it (S1, unchanged): a projection of
  the placement log, written in the same transaction.
- ``subjects``, ``subject_aliases``, ``story_subjects``: the subjects the judge named, their aliases, which stories
  are about them.
- ``placements``: the placement log, only added to; ``position`` is what an ``IndexMark`` points into.
- ``judge_versions`` (the archive, by fingerprint) and ``versions_in_force`` (one row per start): only added to.
- ``story_vectors``: the tables finder's projection, one lead vector per story, tagged with its model.
- ``reading_vectors``: the reading-vectors cache, by model and reading fingerprint; never wins over the model.
- ``model_answers``: one record, when the models last placed an item.
- the shared tables (stored replies, waiting work)."""

from datetime import datetime
from typing import Any, ClassVar, Final
from uuid import UUID

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, MetaData, UniqueConstraint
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
    image: Mapped[str | None]
    """The preview picture's checked link, from the reading that brought ``text``."""
    refuses: Mapped[list[str]] = mapped_column(JSONB)
    """``PreviewRefusal``s of that same reading."""


class KeptVerdictRow(StoryDeskBase, AuditMixin):
    """A verdict paid for and not carried out yet (``ports.KeptVerdict``); deleted when its item is placed."""

    __tablename__ = "kept_verdicts"

    item_id: Mapped[str] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    placement_id: Mapped[UUID]
    question: Mapped[str]
    verdict: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """``sameness.tasks.Verdict``."""


class MemberRow(StoryDeskBase, AuditMixin):
    """An item's place in a story. One revision of an item belongs to one story, so nothing is placed twice."""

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
    """What is told (``StoryChanged.version``)."""
    revision: Mapped[int] = mapped_column(BigInteger)
    """Every record (``StoryChanged.revision``): what a save is made over."""
    told_at: Mapped[datetime]
    follows: Mapped[UUID | None]
    description: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """``sameness.readings.StoryDescription``, as the judge wrote it."""
    lead_reading: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """``sameness.readings.ReportReading``."""
    headline: Mapped[str]
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    """``contracts.published.Summary`` as it is sent; ``NULL`` for none."""
    lead: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """``contracts.published.Lead``."""
    pictures: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """``contracts.published.StoryPicture`` each, as sent, in order: every member's, folded by address."""
    lead_item_id: Mapped[str]
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    members: Mapped[list[MemberRow]] = relationship(
        lazy="selectin", order_by=lambda: (MemberRow.created_at, MemberRow.item_id)
    )


class SubjectRow(StoryDeskBase, AuditMixin):
    """A subject the judge named; ``named_under``: the guide it was named under."""

    __tablename__ = "subjects"

    subject_id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    named_under: Mapped[str]


class SubjectAliasRow(StoryDeskBase, AuditMixin):
    __tablename__ = "subject_aliases"

    subject_id: Mapped[UUID] = mapped_column(ForeignKey("subjects.subject_id"), primary_key=True)
    alias: Mapped[str] = mapped_column(primary_key=True)
    added_under: Mapped[str]


class StorySubjectRow(StoryDeskBase, AuditMixin):
    __tablename__ = "story_subjects"

    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"), primary_key=True)
    subject_id: Mapped[UUID] = mapped_column(ForeignKey("subjects.subject_id"), primary_key=True)


class JudgeVersionRow(StoryDeskBase, AuditMixin):
    """The version archive: every judge version Story desk put in force, by fingerprint. Only added to."""

    __tablename__ = "judge_versions"

    fingerprint: Mapped[str] = mapped_column(primary_key=True)
    guide: Mapped[str]
    guide_fingerprint: Mapped[str]
    examples: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """``GradedPair`` as in a bundle's ``examples.json``."""
    examples_fingerprint: Mapped[str]
    """A fingerprint, or ``none``."""
    parent: Mapped[str | None]
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class VersionInForceRow(StoryDeskBase, AuditMixin):
    """One row per start: from ``created_at`` on, ``created_by`` placed under ``fingerprint``. Only added to."""

    __tablename__ = "versions_in_force"

    position: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(ForeignKey("judge_versions.fingerprint"))


class PlacementRow(StoryDeskBase, AuditMixin):
    """The placement log: one decision per row, only added to (``domain.placement.PlacementRecord``). An event row:
    ``created_at`` and ``created_by`` are when and by which event it was placed."""

    __tablename__ = "placements"

    placement_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    item_id: Mapped[str]
    revision: Mapped[int]
    outcome: Mapped[str]
    """``joined`` or ``founded``."""
    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"))
    follows: Mapped[UUID | None]
    cause: Mapped[str]
    judge_prompt: Mapped[str]
    judge_model: Mapped[str]
    judge_version: Mapped[str] = mapped_column(ForeignKey("judge_versions.fingerprint"))
    guide: Mapped[str]
    example_set: Mapped[str]
    """A fingerprint, or ``none``."""
    examples_read: Mapped[list[str]] = mapped_column(JSONB)
    finder: Mapped[str]
    finder_mark: Mapped[int] = mapped_column(BigInteger)
    offered_stories: Mapped[list[str]] = mapped_column(JSONB)
    offered_subjects: Mapped[list[str]] = mapped_column(JSONB)
    offered_descriptions: Mapped[list[str]] = mapped_column(JSONB)
    subjects: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    """``SubjectChoice`` as the judge named them."""
    joined_within: Mapped[float | None]
    """``PlacementRecord.joined_within``."""


class StoryVectorRow(StoryDeskBase, AuditMixin):
    """The tables finder's projection: a story's lead vector. Only vectors of one model can be compared, so each names
    its own; their length is the model's, so the column has none."""

    __tablename__ = "story_vectors"

    story_id: Mapped[UUID] = mapped_column(ForeignKey("stories.story_id"), primary_key=True)
    vector: Mapped[list[float]] = mapped_column(VECTOR())
    model: Mapped[str]


class ReadingVectorRow(StoryDeskBase, AuditMixin):
    """The reading-vectors cache: one reading's vector from one model. A cache only: emptying it loses nothing."""

    __tablename__ = "reading_vectors"

    model: Mapped[str] = mapped_column(primary_key=True)
    reading: Mapped[str] = mapped_column(primary_key=True)
    """``sameness.readings.reading_fingerprint``."""
    vector: Mapped[list[float]] = mapped_column(VECTOR())


class ItemInHandRow(StoryDeskBase, AuditMixin):
    """One record at most: the item revision being placed now."""

    __tablename__ = "item_in_hand"

    name: Mapped[str] = mapped_column(primary_key=True)
    subject: Mapped[str]


class ModelAnswersRow(StoryDeskBase, AuditMixin):
    """One record: ``updated_at`` is when the models last placed an item, ``updated_by`` the event they did it for."""

    __tablename__ = "model_answers"

    name: Mapped[str] = mapped_column(primary_key=True)
