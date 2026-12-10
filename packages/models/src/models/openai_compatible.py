"""The ``ModelPort`` adapter for any OpenAI-compatible URL (S2). Never sends a ``tools`` parameter."""

from collections.abc import Sequence

from pydantic import BaseModel, SecretStr

from checked_line.untrusted import UntrustedText
from models.port import JudgeTask, ModelError, Vector
from observability.port import Tracer
from primitives.result import Result


class OpenAICompatibleModels:
    """Satisfies ``models.port.ModelPort``; every call traced as a generation (prompt name and version, model)."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: SecretStr,
        judge_model: str,
        embed_model: str,
        timeout_seconds: float,
        tracer: Tracer,
    ) -> None:
        raise NotImplementedError

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        raise NotImplementedError

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        raise NotImplementedError
