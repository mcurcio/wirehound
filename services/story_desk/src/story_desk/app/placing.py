"""Placing one item revision: the decision (model calls, no transaction open across one) and its commit (one
transaction, no model call). The one placing core: the event handlers and the store eval both run it, so placing and
evaluating share one definition (sameness system page, tracer)."""

from dataclasses import dataclass
from typing import final

from contracts.ids import StoryId
from events.handler import Stale
from models.port import Vector
from persistence.ports import UnitOfWork
from primitives.clock import Clock
from sameness.examples import ReadingVectors
from sameness.judge import SamenessJudge
from sameness.readings import PairId, ReportReading, StoryReading, SubjectReading
from sameness.tasks import JudgeError, ModelFailed, Verdict
from sameness.version import JudgeVersion
from story_desk.app.words import WordsJudge
from story_desk.domain.headline import StoryWords
from story_desk.domain.placement import PlacementId
from story_desk.domain.story import Story
from story_desk.ports import Candidates, ReadyItem, StoryDeskScope


@final
@dataclass(frozen=True, slots=True)
class Judged:
    verdict: Verdict
    words: StoryWords | None
    """Of the story it founds, or of the story whose lead can be read for the first time; ``None`` otherwise."""


@final
@dataclass(frozen=True, slots=True)
class JudgeFailed:
    """The sameness judge gave no verdict. Past the revision's bound it is lost (counted): no story is founded without
    the judge."""

    error: JudgeError


@final
@dataclass(frozen=True, slots=True)
class WordsFailed:
    """The judge gave a verdict; the headline judge gave no words. Past the bound the verdict is carried out with the
    title's words (``headline.words_of(None, title)``)."""

    verdict: Verdict
    error: ModelFailed


type Outcome = Judged | JudgeFailed | WordsFailed


@final
@dataclass(frozen=True, slots=True)
class Decision:
    """What was decided for a ready item, and everything it rests on: what the placement record names, and what the
    commit re-checks."""

    placement_id: PlacementId
    item: ReadyItem
    held_story: StoryId | None
    """The story that held the item's last placed revision when it was judged; it is always among those offered."""
    report: ReportReading
    vector: Vector | None
    candidates: Candidates
    offered: tuple[StoryReading, ...]
    """What the judge was shown: the finder's stories and ``held_story``, as read from the records."""
    subjects: tuple[SubjectReading, ...]
    examples: tuple[PairId, ...]
    version: JudgeVersion
    outcome: Outcome


@final
class Placing:
    def __init__(
        self,
        *,
        judge: SamenessJudge,
        words: WordsJudge,
        vectors: ReadingVectors,
        version: JudgeVersion,
        units: UnitOfWork[StoryDeskScope],
        clock: Clock,
        example_limit: int,
    ) -> None:
        """``version``: the judge version in force, loaded once at start; every decision names it."""
        raise NotImplementedError

    async def decide(self, item: ReadyItem, held_story: StoryId | None) -> Decision:
        """In order: the report's vector (``vectors``); the finder's candidates (a short read transaction); the readings
        of the stories offered (the finder's and ``held_story``) and of the subjects; the examples
        (``sameness.examples.pick_examples`` over ``version.examples``); ``judge.place``; then the words of a story it
        founds, or of a story whose lead it is and can be read for the first time. A failed embedding is
        ``JudgeFailed(ModelFailed(...))``. Never holds a transaction across a model call."""
        raise NotImplementedError

    async def commit(self, scope: StoryDeskScope, decision: Decision) -> list[Story] | Stale:
        """Carry out ``decision`` in ``scope``'s transaction; answers the stories a reader sees changed (one or none).

        First ``placements.one_at_a_time``; then ``Stale`` when the item is no longer ready at the decided revision, a
        story other than ``held_story`` now holds it, or ``finder.still_holds`` is false. ``Judged``: subjects applied,
        the story founded or joined (``Stale`` when it ``moved``), the placement record appended, the finder's
        projection kept current, the waiting work done, ``answers.note``. ``JudgeFailed`` and ``WordsFailed``: handed
        to ``story_desk.app.failures.put_back``; ``WordsFailed`` past its bound is carried out with the title's
        words."""
        raise NotImplementedError
