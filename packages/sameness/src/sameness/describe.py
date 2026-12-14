"""``describe``: a story's description under a guide it was not written under (a regroup or a replay, M4)."""

from pydantic import AwareDatetime, BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from models.port import JudgeTask, ModelPort, PromptRef
from primitives.result import Err, Ok, Result
from sameness.readings import NewSubject, StoryDescription
from sameness.rendering import instructions, story_datum
from sameness.tasks import DescribeTask, JudgeError, ModelFailed


class DescribeAnswer(BaseModel):
    """The model's structured output. Subjects come back by name only (``NewSubject``): describing a story offers no
    known subjects, so no id can be named."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    subjects: tuple[UntrustedText, ...]
    happening: UntrustedText
    occurrence: UntrustedText | None
    happened_at: AwareDatetime | None


async def ask_describe(
    models: ModelPort, prompt: PromptRef, task: DescribeTask
) -> Result[StoryDescription, JudgeError]:
    """Ask the model with ``prompt`` and the guide as instructions and the story (its lead's text and old description)
    as data. The answer becomes a ``StoryDescription`` whose subjects are ``NewSubject`` and whose ``written_under``
    is ``task.version.guide.fingerprint``. A model failure is ``ModelFailed``; ``NotOffered`` cannot happen."""
    asked = JudgeTask(
        prompt=instructions(prompt, task.version.guide),
        data={"story": story_datum(task.story)},
        answer=DescribeAnswer,
        about=task.about,
    )
    match await models.judge(asked):
        case Err(error=error):
            return Err(ModelFailed(error))
        case Ok(value=answer):
            return Ok(
                StoryDescription(
                    subjects=tuple(NewSubject(name=name) for name in answer.subjects),
                    happening=answer.happening,
                    occurrence=answer.occurrence,
                    happened_at=answer.happened_at,
                    written_under=task.version.guide.fingerprint,
                )
            )
