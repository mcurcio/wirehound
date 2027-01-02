"""The placement record: one decision, added once, never changed. An event
row: its audit columns (``created_at``, ``created_by``) are when and by which event it was placed."""

from dataclasses import dataclass
from typing import Literal, NewType, Self, final
from uuid import UUID

from contracts.ids import ItemId, StoryId
from primitives.fingerprint import Fingerprint
from sameness.judge import JudgeSetup
from sameness.readings import PairId, SubjectChoice, SubjectId
from sameness.version import JudgeVersionRef

PlacementId = NewType("PlacementId", UUID)
"""UUIDv7 from the clock, minted when the decision is made (before the judge is asked), so the trace of that call can
name it (``about["placement"]``)."""

IndexMark = NewType("IndexMark", int)
"""The point in the placement log a finder's answer reflects: the newest record's ``position`` then, 0 for none."""


@final
@dataclass(frozen=True, slots=True)
class ItemRevisionRef:
    """One item revision: what a placement places, and the subject of its waiting work."""

    item_id: ItemId
    revision: int

    @property
    def subject(self) -> str:
        """``<item_id>/<revision>``: the waiting-work subject, so a new revision of an item starts its attempts anew."""
        return f"{self.item_id}/{self.revision}"

    @classmethod
    def of_subject(cls, subject: str) -> Self:
        """The inverse of :attr:`subject`; ``ValueError`` for anything else."""
        item_id, slash, revision = subject.rpartition("/")
        if not (slash and item_id and revision.isascii() and revision.isdigit() and int(revision) >= 1):
            raise ValueError(f"not an item revision: {subject!r}")
        if str(int(revision)) != revision:
            raise ValueError(f"not an item revision: {subject!r}")
        return cls(ItemId(item_id), int(revision))


@final
@dataclass(frozen=True, slots=True)
class Joined:
    story_id: StoryId


@final
@dataclass(frozen=True, slots=True)
class Founded:
    story_id: StoryId
    follows: StoryId | None


@final
@dataclass(frozen=True, slots=True)
class FinderRef:
    version: Fingerprint
    """The candidate finder's fingerprint: its adapter, embedding model and settings."""
    mark: IndexMark


@final
@dataclass(frozen=True, slots=True)
class OfferedRef:
    """What the judge was shown, as shown."""

    stories: tuple[StoryId, ...]
    subjects: tuple[SubjectId, ...]
    descriptions: tuple[Fingerprint, ...]
    """Each offered story's description fingerprint, in the order of ``stories``."""


@final
@dataclass(frozen=True, slots=True)
class PlacementRecord:
    placement_id: PlacementId
    report: ItemRevisionRef
    outcome: Joined | Founded
    cause: Literal["arrived"]
    """M4 adds ``regroup``."""
    judge: JudgeSetup
    version: JudgeVersionRef
    examples_read: tuple[PairId, ...]
    """The graded pairs the judge was shown, nearest first."""
    finder: FinderRef
    offered: OfferedRef
    subjects: tuple[SubjectChoice, ...]
    """What the judge named: known subjects, aliases, new ones."""
    joined_within: float | None
    """The distance under which the report joined its one near story without the judge being asked; ``None``: the judge
    was asked. ``judge``, ``version`` and ``finder`` are those in force either way."""
