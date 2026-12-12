"""The one examples picker: the graded pairs nearest a case, for placing, checks and training alike (module page,
design rule 2), and the reading-vectors port it needs from outside."""

import math
from collections.abc import Sequence
from typing import Final, Protocol

from models.port import ModelError, Vector
from primitives.result import Err, Ok, Result
from sameness.readings import GradedPair, Reading, reading_fingerprint
from sameness.version import ExampleSet


class ReadingVectors(Protocol):
    """Turns readings into vectors placing them by meaning, so "nearest" can be measured. One embedding model for
    every caller. What is embedded is ``sameness.readings.meaning_text``; an adapter may cache by
    ``reading_fingerprint`` and the model's name, and a cache never wins over the model."""

    async def vectors(self, readings: Sequence[Reading]) -> Result[tuple[Vector | None, ...], ModelError]:
        """One answer per reading, in order; the vectors all of one length. ``None`` for a reading whose meaning text is
        empty: no endpoint is asked to embed nothing."""
        ...


async def pick_examples(
    examples: ExampleSet, case: Sequence[Reading], vectors: ReadingVectors, *, limit: int
) -> Result[tuple[GradedPair, ...], ModelError]:
    """At most ``limit`` pairs of ``examples``, the nearest first.

    A pair's distance is the smallest cosine distance between any reading of ``case`` and either side of the pair; a
    side or case reading without a vector is farthest (distance 1); ties go by ``pair_id``. Never the case itself: a
    pair with a side whose ``reading_fingerprint`` equals a case reading's is left out. With no examples, or ``limit``
    0, nothing is asked of ``vectors``. Nearness is the only rule: no grade, grader or date weighs in."""
    own = {reading_fingerprint(reading) for reading in case}
    pairs = [
        pair
        for pair in examples.pairs
        if reading_fingerprint(pair.a) not in own and reading_fingerprint(pair.b) not in own
    ]
    if not pairs or limit <= 0:
        return Ok(())
    match await vectors.vectors((*case, *(side for pair in pairs for side in (pair.a, pair.b)))):
        case Err() as failed:
            return failed
        case Ok(value=found):
            pass
    near, sides = found[: len(case)], found[len(case) :]
    distances = {
        pair.pair_id: min((_distance(one, side) for one in near for side in sides[2 * at : 2 * at + 2]), default=_FAR)
        for at, pair in enumerate(pairs)
    }
    return Ok(tuple(sorted(pairs, key=lambda pair: (distances[pair.pair_id], pair.pair_id))[:limit]))


_FAR: Final = 1.0
"""The distance of a reading without a vector, from anything."""


def _distance(one: Vector | None, other: Vector | None) -> float:
    """Cosine distance; :data:`_FAR` when either is missing, of no length, or the two lengths differ."""
    if one is None or other is None or len(one) != len(other):
        return _FAR
    norms = math.hypot(*one) * math.hypot(*other)
    return 1.0 - sum(a * b for a, b in zip(one, other, strict=True)) / norms if norms else _FAR
