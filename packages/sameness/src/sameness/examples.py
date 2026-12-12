"""The one examples picker: the graded pairs nearest a case, for placing, checks and training alike (module page,
design rule 2), and the reading-vectors port it needs from outside."""

from collections.abc import Sequence
from typing import Protocol

from models.port import ModelError, Vector
from primitives.result import Result
from sameness.readings import GradedPair, Reading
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
    raise NotImplementedError
