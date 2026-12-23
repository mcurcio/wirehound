"""``ModelPort`` (interfaces §3)."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal, NewType, Protocol, TypeAliasType, final, get_args, get_origin
from uuid import UUID

from pydantic import BaseModel

from checked_line.line import CheckedLine
from checked_line.untrusted import UntrustedText
from primitives.result import Result

type Vector = tuple[float, ...]

TRACE_GROUP: Final = "placement"
"""``JudgeTask.about`` key whose value, a UUID, names the one trace all of a decision's calls go to."""
TRACE_SESSION: Final = "item"
"""``JudgeTask.about`` key whose value names the session a trace belongs to: every decision about one item."""

type ModelError = Literal["unavailable", "unanswered", "malformed", "refused"]
"""``unavailable``: the endpoint says that it answers nobody now. ``unanswered``: this request got no answer, and that
alone does not say whether the endpoint is at fault or the text in it; only whether others are answered does.
``malformed``: the reply is not what was asked for. ``refused``: the model declined."""

type JudgeDatum = (
    UntrustedText | CheckedLine | datetime | UUID | bool | tuple[JudgeDatum, ...] | Mapping[str, JudgeDatum] | None
)
"""What a prompt's data block may hold, nested as deep as a reading needs (a story, its lead, its subjects); rendered
as JSON data, never as instructions. A ``StoryId`` or ``SubjectId`` is a ``UUID``. No ``str``: a plain string would let
unchecked text in without ``UntrustedText``'s mark."""


@final
@dataclass(frozen=True, slots=True)
class PromptRef:
    """A prompt file in the repo: its name and version, stamped into the trace, and what it says."""

    name: str
    version: str
    text: str
    """Sent as the instructions. Whoever makes a ``PromptRef`` has read the file, so a missing one stops the start."""


@final
@dataclass(frozen=True, slots=True)
class JudgeTask[A: BaseModel]:
    """One structured judgement. ``answer``'s text fields must be typed ``UntrustedText`` (``TypeError`` at construction
    otherwise), so model output never becomes a plain string."""

    prompt: PromptRef
    data: Mapping[str, JudgeDatum]
    answer: type[A]
    about: Mapping[str, str]
    """The ids of the item and the stories the question is about, for the trace only: the model never gets them.
    Two keys also group the traces: ``TRACE_GROUP`` (a UUID: every call of one decision in one trace) and
    ``TRACE_SESSION`` (every decision about one item in one session)."""

    def __post_init__(self) -> None:
        if plain := tuple(_plain_text(self.answer, self.answer.__name__, frozenset())):
            raise TypeError(f"a model's text is UntrustedText, not str: {', '.join(plain)}")


def _plain_text(annotation: object, place: str, within: frozenset[object]) -> Iterator[str]:
    """Every place in ``annotation`` typed ``str``, under whatever name, container or nested model."""
    if annotation is str:
        yield place
    elif isinstance(annotation, NewType):
        yield from _plain_text(annotation.__supertype__, place, within)
    elif isinstance(annotation, TypeAliasType):
        if annotation not in within:
            yield from _plain_text(annotation.__value__, place, within | {annotation})
    elif isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in within:
            for name, field in annotation.model_fields.items():
                yield from _plain_text(field.annotation, f"{place}.{name}", within | {annotation})
    else:
        for part in (get_origin(annotation), *get_args(annotation)):
            if part is not None:
                yield from _plain_text(part, place, within)


class TraceNotes(Protocol):
    def note(self, about: Mapping[str, str], *, name: str, kept: bool, comment: str | None) -> None:
        """Record a program's check of an answer (``kept``: it keeps the rules ``name`` stands for; ``comment``: which
        it breaks) on the trace of the calls ``about`` names (``TRACE_GROUP``), at most once per trace and name. Best
        effort: never raises, and does nothing where nothing is traced or ``about`` names no trace."""
        ...


@final
class NoNotes:
    """``TraceNotes`` that record nothing: where nothing is traced (the store eval, tests)."""

    def note(self, about: Mapping[str, str], *, name: str, kept: bool, comment: str | None) -> None:
        del about, name, kept, comment


@final
@dataclass(frozen=True, slots=True)
class SentCall:
    """A judgement as it goes over the wire: the instructions (the prompt and the answer's schema) and the data block,
    each one message's text. A traced call's input holds both, so a call can be sent again exactly as it was."""

    instructions: str
    data: str


class ModelPort(Protocol):
    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        """One vector per text, in order, from the install's embedding model."""
        ...

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        """Structured output validated against ``task.answer`` here, again, whatever the gateway claims."""
        ...


class ReplayPort(Protocol):
    async def replay[A: BaseModel](self, call: SentCall, answer: type[A], *, name: str) -> Result[A, ModelError]:
        """``call`` sent again as it is, its reply read as ``answer``, as ``ModelPort.judge`` reads one (one more try
        when it does not fit). ``name`` names the call in a trace."""
        ...
