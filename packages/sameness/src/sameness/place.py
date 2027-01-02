"""``place``: where a report goes. The model's structured answer, and what is taken of it."""

from collections.abc import Collection
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from checked_line.untrusted import UntrustedText, storable_json
from contracts.ids import StoryId
from models.port import JudgeTask, ModelPort, PromptRef
from primitives.result import Err, Ok, Result
from sameness.readings import KnownSubject, StoryDescription, SubjectChoice, SubjectId
from sameness.rendering import example_datum, instructions, report_datum, story_datum, subject_datum
from sameness.tasks import JudgeError, ModelFailed, New, NotOffered, PlaceTask, Same, Verdict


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
    asked = place_task(prompt, task)
    match await models.judge(asked):
        case Err(error=error):
            return Err(ModelFailed(error))
        case Ok(value=place):
            # Its texts go into records: one Postgres refuses would fail its item at every try, and be paid for again.
            kept = PlaceAnswer.model_validate(storable_json(place.model_dump(mode="json")))
            return _taken(kept.answer, task)


def not_offered(
    answer: SameAnswer | NewAnswer, *, stories: Collection[UUID], subjects: Collection[UUID]
) -> list[StoryId | SubjectId]:
    """The stories and known subjects ``answer`` names that are not among those offered, in the order it names them:
    the story it joins or follows, then its subjects."""
    named: tuple[StoryId | None, ...] = (answer.story_id,) if isinstance(answer, SameAnswer) else (answer.follows,)
    unknown: list[StoryId | SubjectId] = [story for story in named if story is not None and story not in stories]
    unknown += [
        each.subject_id
        for each in answer.subjects
        if isinstance(each, KnownSubject) and each.subject_id not in subjects
    ]
    return unknown


def place_task(prompt: PromptRef, task: PlaceTask) -> JudgeTask[PlaceAnswer]:
    """The judgement :func:`ask_place` asks: ``prompt`` and the guide as instructions; the report, candidates,
    subjects and examples as data. An eval set renders its labelled cases with it."""
    return JudgeTask(
        prompt=instructions(prompt, task.version.guide),
        data={
            "report": report_datum(task.report),
            "candidates": tuple(story_datum(story) for story in task.candidates),
            "subjects": tuple(subject_datum(subject) for subject in task.subjects),
            "examples": tuple(example_datum(pair) for pair in task.examples),
        },
        answer=PlaceAnswer,
        about={**task.about, "guide": task.version.guide.fingerprint, "version": task.version.fingerprint},
    )


def _taken(answer: SameAnswer | NewAnswer, task: PlaceTask) -> Result[Verdict, JudgeError]:
    unknown = not_offered(
        answer,
        stories={story.story_id for story in task.candidates},
        subjects={subject.subject_id for subject in task.subjects},
    )
    if unknown:
        return Err(NotOffered(unknown[0]))
    if isinstance(answer, SameAnswer):
        return Ok(Same(story_id=answer.story_id, subjects=answer.subjects))
    description = StoryDescription(
        subjects=answer.subjects,
        happening=answer.happening,
        occurrence=answer.occurrence,
        happened_at=answer.happened_at,
        written_under=task.version.guide.fingerprint,
    )
    return Ok(New(description=description, follows=answer.follows))
