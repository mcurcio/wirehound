"""The judge's three questions and their answers: what each is asked with, what it answers, how it fails."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, final

from contracts.ids import StoryId
from models.port import ModelError
from sameness.readings import (
    GradedPair,
    ReportReading,
    StoryDescription,
    StoryReading,
    SubjectChoice,
    SubjectId,
    SubjectReading,
)
from sameness.version import JudgeVersion


@final
@dataclass(frozen=True, slots=True)
class PlaceTask:
    """Story desk: where does this report go? Always asked, also with no candidates: the judge founds every story."""

    report: ReportReading
    candidates: tuple[StoryReading, ...]
    """May be empty."""
    subjects: tuple[SubjectReading, ...]
    """Known subjects the finder offered; may be empty."""
    version: JudgeVersion
    examples: tuple[GradedPair, ...]
    """The nearest graded pairs, picked by ``sameness.examples.pick_examples``; may be empty."""
    about: Mapping[str, str]
    """Ids for the trace only (the placement id, the item): the model never gets them."""


@final
@dataclass(frozen=True, slots=True)
class DescribeTask:
    """A story under a guide it was not written under (a regroup, a replay's candidates: M4)."""

    story: StoryReading
    version: JudgeVersion
    about: Mapping[str, str]


@final
@dataclass(frozen=True, slots=True)
class CompareTask:
    """Oversight (M4) and the store eval: is ``b`` the same news as ``a``? Places nothing."""

    a: StoryReading
    b: StoryReading | ReportReading
    version: JudgeVersion
    examples: tuple[GradedPair, ...]
    about: Mapping[str, str]


@final
@dataclass(frozen=True, slots=True)
class Same:
    """The report tells the news of an offered story."""

    story_id: StoryId
    subjects: tuple[SubjectChoice, ...]
    """What this report adds: aliases of known subjects, or subjects new to the story."""


@final
@dataclass(frozen=True, slots=True)
class New:
    """The report founds a story: its description, and the offered story it follows, if its happening is caused by
    or changes that story's."""

    description: StoryDescription
    """``written_under`` is the version's guide fingerprint, set by the judge's code, never by the model."""
    follows: StoryId | None


type Verdict = Same | New

type Comparison = Literal["same-news", "different-news", "unsure"]
"""``unsure`` goes to the grader's queue (M4); it is never taken for either answer."""


@final
@dataclass(frozen=True, slots=True)
class ModelFailed:
    error: ModelError


@final
@dataclass(frozen=True, slots=True)
class NotOffered:
    """The model named a story or subject it was not shown. Counted like ``malformed``."""

    id: StoryId | SubjectId


type JudgeError = ModelFailed | NotOffered
