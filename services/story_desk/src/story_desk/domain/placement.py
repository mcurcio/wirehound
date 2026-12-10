"""Placement (interfaces §8): link step first; S2 adds meaning and the same-story judge."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, final

from pydantic import BaseModel, ConfigDict

from checked_line.line import LineRefusal
from contracts.ids import StoryId
from models.port import ModelError
from primitives.result import Result


@final
@dataclass(frozen=True, slots=True)
class Sighting:
    """The item's link is already held by a story: no model."""

    story_id: StoryId


@final
@dataclass(frozen=True, slots=True)
class NewStory:
    """Nothing within the distance."""


@final
@dataclass(frozen=True, slots=True)
class AskJudge:
    offered: tuple[StoryId, ...]


type PlacementStep = Sighting | NewStory | AskJudge


class Same(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["same"] = "same"
    story_id: StoryId


class Development(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["development"] = "development"
    follows: StoryId


class New(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["new"] = "new"


class SameStoryAnswer(BaseModel):
    """The same-story judge's structured output (S2). Holds ids only: no text field."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Same | Development | New


@final
@dataclass(frozen=True, slots=True)
class ModelFailed:
    error: ModelError


@final
@dataclass(frozen=True, slots=True)
class NotOffered:
    """Counted as ``malformed``."""

    story_id: StoryId


@final
@dataclass(frozen=True, slots=True)
class LineRefused:
    """The headline judge is asked again on resume."""

    reason: LineRefusal


@final
@dataclass(frozen=True, slots=True)
class IndexKeptMoving:
    """Judged again up to the bound, then parked."""


type PlacementError = ModelFailed | NotOffered | LineRefused | IndexKeptMoving
"""Each parks as waiting work, trigger: the next item event of any item."""


def first_step(
    held_story: StoryId | None, nearest: Sequence[tuple[StoryId, float]], *, max_distance: float, offer: int
) -> PlacementStep:
    """A held link wins; else the ``offer`` nearest within ``max_distance`` go to the judge; else a new story.
    S1 calls it with no neighbours."""
    raise NotImplementedError


def accept(answer: SameStoryAnswer, offered: Sequence[StoryId]) -> Result[Same | Development | New, NotOffered]:
    """Refuse an answer naming a story it was not offered."""
    raise NotImplementedError
