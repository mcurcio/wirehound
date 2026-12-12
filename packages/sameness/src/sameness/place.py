"""``place``: where a report goes. The model's structured answer, and what is taken of it."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.port import ModelPort, PromptRef
from primitives.result import Result
from sameness.readings import SubjectChoice
from sameness.tasks import JudgeError, PlaceTask, Verdict


class SameAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["same"]
    story_id: StoryId
    subjects: tuple[SubjectChoice, ...]


class NewAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    verdict: Literal["new"]
    subjects: tuple[SubjectChoice, ...]
    happening: UntrustedText
    occurrence: UntrustedText | None
    happened_at: AwareDatetime | None
    follows: StoryId | None


class PlaceAnswer(BaseModel):
    """The model's structured output (its JSON schema name is the class name). Holds no ``str`` field
    (``models.port.JudgeTask`` refuses one)."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Annotated[SameAnswer | NewAnswer, Field(discriminator="verdict")]


async def ask_place(models: ModelPort, prompt: PromptRef, task: PlaceTask) -> Result[Verdict, JudgeError]:
    """Ask the model, with ``prompt`` and the guide as instructions and the report, candidates, subjects and examples
    as data (``sameness.rendering``), then take its answer:

    - ``same`` naming a story not among ``task.candidates``, ``follows`` naming one, or a known subject not among
      ``task.subjects``: ``NotOffered`` (the first such id).
    - ``new``: :class:`sameness.tasks.New` with ``written_under`` = ``task.version.guide.fingerprint``.
    - a model failure: ``ModelFailed``.

    Asked even with no candidates and no subjects: the judge founds every story."""
    raise NotImplementedError
