"""An eval set's parts: its items, the desk's recorded calls they are taken from, and what a set is (its call, its
answer, its code checks and bars). Pure: no I/O; ``eval_sets`` keeps sets in Langfuse and runs them."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, final

from pydantic import BaseModel

from evals.picks import Bar
from models.port import SentCall

ANSWERED: Final = "answered"
IN_TIME: Final = "in_time"


@final
@dataclass(frozen=True, slots=True)
class SetItem:
    """An item to add to a set: a stable id, the call, what is known of its answer, and where it came from (a traced
    call's ids, or none for a rendered case)."""

    id: str
    call: SentCall
    expected: Mapping[str, object]
    metadata: Mapping[str, str]
    source_trace_id: str | None = None
    source_observation_id: str | None = None


@final
@dataclass(frozen=True, slots=True)
class RecordedCall:
    """A call the desk made, as its trace holds it: the call, the reply's text, and the trace's metadata (the call's
    ``about``, its ``prompt_name`` and ``prompt_version``)."""

    id: str
    trace_id: str
    call: SentCall
    reply: str
    about: Mapping[str, str] = field(default_factory=dict)


type Check = Callable[[SentCall, Mapping[str, object], BaseModel], Sequence[tuple[str, bool, str | None]]]
"""A set's code checks of an answer: the item's call, its expected output, and the candidate's answer, to each check
that applies to the item: its name, whether it is kept, and a comment."""


@final
@dataclass(frozen=True, slots=True)
class SetSpec:
    """An eval set: its dataset's name (it names what its items were asked with, so a new prompt is a new set), the
    call it holds (the prompt's name, as the live traces name it), what the answer is read as, its code checks and its
    bars."""

    name: str
    observation: str
    description: str
    answer: type[BaseModel]
    bars: tuple[Bar, ...]
    checks: Check = field(default=lambda _call, _expected, _answer: ())
