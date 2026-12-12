"""The store eval's runner: the seed cases through the whole desk (finder, judge, records on a scratch store), the same
placing core the service runs (system page, "Design it twice: the store"). It measures the finder's whole job (is the
first item's story among the second's candidates?), wrong joins and splits with the same judge and guide, and model
calls and seconds per item. Replaces PR 2's ``evaluate-placement``."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import final

from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from models.port import JudgeTask, ModelError, ModelPort, Vector
from persistence.ports import UnitOfWork
from primitives.clock import Clock
from primitives.result import Result
from sameness.seeds import SeedCase
from story_desk.app.placing import Placing
from story_desk.ports import StoryDeskScope


@final
class CountedModels:
    """A ``ModelPort`` that counts the calls it passes on, so a case's calls can be read off."""

    def __init__(self, models: ModelPort) -> None:
        raise NotImplementedError

    @property
    def calls(self) -> int:
        raise NotImplementedError

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        raise NotImplementedError

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        raise NotImplementedError


@final
@dataclass(frozen=True, slots=True)
class Measured:
    case: SeedCase
    answer: str
    """``same``, ``follows`` or ``new`` of the case's own first story; ``same as <id>`` or ``follows <id>`` when it
    named another case's story; else why there was no verdict (``attempts.reason_of``)."""
    found_first: bool
    """The first item's story was among the second's candidates (the finder's whole job)."""
    model_calls: int
    """Of placing the second item."""
    seconds: float
    """Of placing the second item, by the clock."""

    @property
    def wrong_join(self) -> bool:
        """News lost: it joined a story that does not tell it."""
        raise NotImplementedError

    @property
    def wrong_split(self) -> bool:
        """News repeated: ``same`` judged otherwise."""
        raise NotImplementedError


class StoreNotEmpty(Exception):
    """The store holds placements already: the store eval runs on a scratch store only, never on a desk's records."""


async def measure(
    cases: Sequence[SeedCase],
    *,
    placing: Placing,
    units: UnitOfWork[StoryDeskScope],
    counted: CountedModels,
    clock: Clock,
) -> tuple[Measured, ...]:
    """Every case's first item placed (founding stories), then each second item placed among all of them, one at a
    time, through ``placing.decide`` and ``placing.commit``. A second item with the first's link is that address's
    next revision. A verdict-less decision is measured, never committed.

    Raises :class:`StoreNotEmpty` before placing anything when ``PlacementLog.is_empty`` is false, and
    ``primitives.errors.Unavailable`` when the models answer ``unavailable`` or ``unanswered``: half a measurement would
    look like a result."""
    raise NotImplementedError
