"""``describe``: a story's description under a guide it was not written under (a regroup or a replay, M4)."""

from pydantic import AwareDatetime, BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from models.port import ModelPort, PromptRef
from primitives.result import Result
from sameness.readings import StoryDescription
from sameness.tasks import DescribeTask, JudgeError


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
    raise NotImplementedError
