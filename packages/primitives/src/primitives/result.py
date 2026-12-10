"""A value or a typed refusal, matched exhaustively (``match`` plus ``assert_never``).

Used where a refusal is an ordinary outcome the caller must handle (a line that fails its check, a fetch that is
refused, a model that answers badly). Infrastructure failures that mean "try the whole event again later" are not
results: they raise :class:`primitives.errors.Unavailable`.
"""

from dataclasses import dataclass
from typing import final


@final
@dataclass(frozen=True, slots=True)
class Ok[T]:
    """The success arm."""

    value: T


@final
@dataclass(frozen=True, slots=True)
class Err[E]:
    """The refusal arm; ``error`` is a closed vocabulary (a ``Literal`` or a union of frozen records)."""

    error: E


type Result[T, E] = Ok[T] | Err[E]
