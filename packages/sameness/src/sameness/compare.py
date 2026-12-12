"""``compare``: is ``b`` the same news as ``a``? Places nothing (Oversight's checks, M4; the store eval)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from models.port import JudgeDatum, JudgeTask, ModelPort, PromptRef
from primitives.result import Err, Ok, Result
from sameness.readings import StoryReading
from sameness.rendering import example_datum, instructions, report_datum, story_datum
from sameness.tasks import CompareTask, Comparison, JudgeError, ModelFailed


class CompareAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Literal["same-news", "different-news", "unsure"]


async def ask_compare(models: ModelPort, prompt: PromptRef, task: CompareTask) -> Result[Comparison, JudgeError]:
    """Ask the model with ``prompt`` and the guide as instructions and both readings and the examples as data. The
    answer is taken as given: ``unsure`` stays ``unsure``. A model failure is ``ModelFailed``."""
    b: JudgeDatum = story_datum(task.b) if isinstance(task.b, StoryReading) else report_datum(task.b)
    asked = JudgeTask(
        prompt=instructions(prompt, task.version.guide),
        data={
            "a": story_datum(task.a),
            "b": b,
            "examples": tuple(example_datum(pair) for pair in task.examples),
        },
        answer=CompareAnswer,
        about=task.about,
    )
    match await models.judge(asked):
        case Err(error=error):
            return Err(ModelFailed(error))
        case Ok(value=compared):
            return Ok(compared.answer)
