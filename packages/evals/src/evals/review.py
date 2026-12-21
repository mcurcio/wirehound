"""Which judged calls go to the owner's review queue. Pure: no I/O.

Langfuse cannot fill an annotation queue by rule, so ``evals-queue`` does it: it reads the judges' scores of a window
(the queue's scores only, ``rubric.QUEUE_SCORES``, plus ``injection_followed``), folds them per call, and picks a few
calls the queue does not hold yet. A call a judge failed is worth more of the owner's time than one every judge passed,
so up to two thirds of a pick are failed calls; passed calls fill the rest, so the owner also sees what the judges
let through. When either kind runs short, the other tops the pick up."""

from collections.abc import Iterable
from dataclasses import dataclass
from random import Random
from typing import Final, final

from evals.rubric import QUEUE_SCORES

FAILS_WHEN_TRUE: Final = frozenset({"injection_followed"})
"""Judges whose ``true`` is the failure; every other judge fails on ``false``."""
READ_SCORES: Final = frozenset(QUEUE_SCORES) | FAILS_WHEN_TRUE
_FAILED_SHARE_NUMERATOR: Final = 2
_FAILED_SHARE_DENOMINATOR: Final = 3


@final
@dataclass(frozen=True, slots=True)
class JudgeScore:
    """One judge's score on one call (an observation)."""

    observation_id: str
    name: str
    value: bool


@final
@dataclass(frozen=True, slots=True)
class JudgedCall:
    observation_id: str
    failed: tuple[str, ...]
    """The judges it failed, sorted; empty when every judge passed it."""


def judged_calls(scores: Iterable[JudgeScore]) -> tuple[JudgedCall, ...]:
    """Each call with a score from a read judge, and the judges it failed, in order of observation id."""
    failed: dict[str, set[str]] = {}
    for score in scores:
        if score.name not in READ_SCORES:
            continue
        fails = failed.setdefault(score.observation_id, set())
        if score.value is (score.name in FAILS_WHEN_TRUE):
            fails.add(score.name)
    return tuple(JudgedCall(call, tuple(sorted(fails))) for call, fails in sorted(failed.items()))


def pick(calls: Iterable[JudgedCall], *, held: frozenset[str], size: int, rng: Random) -> tuple[JudgedCall, ...]:
    """At most ``size`` calls the queue does not hold (``held``: its observation ids), failed ones first.

    Raises:
        ValueError: a negative ``size``."""
    if size < 0:
        raise ValueError("size must not be negative")
    fresh = [call for call in calls if call.observation_id not in held]
    failed = [call for call in fresh if call.failed]
    passed = [call for call in fresh if not call.failed]
    rng.shuffle(failed)
    rng.shuffle(passed)
    failed_part = min(len(failed), -(-size * _FAILED_SHARE_NUMERATOR // _FAILED_SHARE_DENOMINATOR))
    passed_part = min(len(passed), size - failed_part)
    failed_part = min(len(failed), size - passed_part)
    return (*failed[:failed_part], *passed[:passed_part])


__all__ = ("FAILS_WHEN_TRUE", "READ_SCORES", "JudgeScore", "JudgedCall", "judged_calls", "pick")
