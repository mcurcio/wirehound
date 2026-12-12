"""``compare``: is ``b`` the same news as ``a``? Places nothing (Oversight's checks, M4; the store eval)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from models.port import ModelPort, PromptRef
from primitives.result import Result
from sameness.tasks import CompareTask, Comparison, JudgeError


class CompareAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    answer: Literal["same-news", "different-news", "unsure"]


async def ask_compare(models: ModelPort, prompt: PromptRef, task: CompareTask) -> Result[Comparison, JudgeError]:
    """Ask the model with ``prompt`` and the guide as instructions and both readings and the examples as data. The
    answer is taken as given: ``unsure`` stays ``unsure``. A model failure is ``ModelFailed``."""
    raise NotImplementedError
