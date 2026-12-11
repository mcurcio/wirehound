"""Placement: which stories an item is compared with, what the same-story judge may answer, and what becomes of an
answer. Two versions are never one story, whatever the judge says (``story_desk.domain.versions``)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, assert_never, final

from pydantic import BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from contracts.internal.events import ItemEvidence
from models.port import ModelError
from primitives.result import Err, Ok, Result
from story_desk.domain.versions import Version, titles_telling, told_apart


@final
@dataclass(frozen=True, slots=True)
class Near:
    """A story an item could belong to."""

    story_id: StoryId
    versions: tuple[frozenset[Version], ...]
    """``Story.versions``."""
    held_at: int | None = None
    """The revision at which it holds the item in question, when it is the story that holds the item's last text."""

    def told_apart(self, arrived: ItemEvidence) -> bool:
        return told_apart(self.versions, arrived, held_at=self.held_at)

    def titles_telling(self, arrived: ItemEvidence) -> tuple[UntrustedText, ...]:
        """The titles that tell ``arrived`` apart from it, the newest first."""
        return titles_telling(self.versions, arrived, held_at=self.held_at)


@final
@dataclass(frozen=True, slots=True)
class NewStory:
    """Nothing it could be is held."""


@final
@dataclass(frozen=True, slots=True)
class AskJudge:
    offered: tuple[StoryId, ...]


class Same(BaseModel):
    """The item tells the story's own news."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["same"] = "same"
    story_id: StoryId


class Development(BaseModel):
    """News that moves on from a story: the next release, the confirmed rumour."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["development"] = "development"
    follows: StoryId


class New(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["new"] = "new"


class SameStoryAnswer(BaseModel):
    """The same-story judge's structured output. Holds ids only: no text field."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Same | Development | New


@final
@dataclass(frozen=True, slots=True)
class ModelFailed:
    error: ModelError


@final
@dataclass(frozen=True, slots=True)
class NotOffered:
    """The judge named a story it was not offered."""

    story_id: StoryId


type PlacementError = ModelFailed | NotOffered
"""Each leaves the item waiting, trigger: the next item event of any item."""


def reason_of(error: PlacementError) -> str:
    """Why an item waits, in a closed vocabulary for the waiting-work record: never outside text."""
    match error:
        case ModelFailed(error=kind):
            return f"model-{kind}"
        case NotOffered():
            return "not-offered"
        case _:
            assert_never(error)


def is_attempt(error: PlacementError, *, others_answered: bool) -> bool:
    """Whether the failure says something about the item, so that it counts against its bound. No item is lost to an
    outage, however long. ``others_answered``: the models have placed another item since this one was last tried. Then
    an endpoint that gave this one no answer is not down, and it is the item that gets none."""
    match error:
        case ModelFailed(error="unavailable"):
            return False
        case ModelFailed(error="unanswered"):
            return others_answered
        case _:
            return True


def first_step(near: Sequence[Near]) -> NewStory | AskJudge:
    """With nothing near there is nothing to ask. ``MeaningIndex.nearest`` has applied the distance and the number."""
    return AskJudge(tuple(each.story_id for each in near)) if near else NewStory()


def accept(
    answer: SameStoryAnswer, offered: Sequence[Near], arrived: ItemEvidence
) -> Result[Same | Development | New, NotOffered]:
    """Refuse an answer naming a story it was not offered; take ``Same`` as a story the item is told apart from for a
    development of it."""
    given = answer.answer
    if isinstance(given, New):
        return Ok(given)
    named = given.story_id if isinstance(given, Same) else given.follows
    story = next((each for each in offered if each.story_id == named), None)
    if story is None:
        return Err(NotOffered(named))
    if isinstance(given, Same) and story.told_apart(arrived):
        return Ok(Development(follows=named))
    return Ok(given)
