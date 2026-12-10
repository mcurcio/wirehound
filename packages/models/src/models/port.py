"""``ModelPort`` (interfaces §3)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, final

from pydantic import BaseModel

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from primitives.result import Result

type Vector = tuple[float, ...]

type ModelError = Literal["unavailable", "malformed", "refused"]
"""``unavailable`` gateway down or timed out (waiting work); ``malformed`` failed our schema or named an id it was
not offered; ``refused`` the model declined."""

type JudgeDatum = UntrustedText | CheckedLine | datetime | tuple[StoryId, ...]
"""What a prompt's data block may hold; rendered as data, never as instructions."""


@final
@dataclass(frozen=True, slots=True)
class PromptRef:
    """A prompt file in the repo and its version, stamped into the trace."""

    name: str
    version: str


@final
@dataclass(frozen=True, slots=True)
class JudgeTask[A: BaseModel]:
    """One structured judgement. ``answer``'s text fields must be typed ``UntrustedText`` (refused at construction
    otherwise), so model output never becomes a plain string."""

    prompt: PromptRef
    data: Mapping[str, JudgeDatum]
    answer: type[A]


class ModelPort(Protocol):
    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        """One vector per text, in order, from the install's embedding model."""
        ...

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        """Structured output validated against ``task.answer`` here, again, whatever the gateway claims."""
        ...
