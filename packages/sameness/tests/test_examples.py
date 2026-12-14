"""The one examples picker: the nearest graded pairs, ties by id, never the case itself."""

from collections.abc import Sequence
from typing import TYPE_CHECKING

import pytest

from models.port import ModelError, Vector
from primitives.result import Err, Ok, Result
from sameness.examples import ReadingVectors, pick_examples
from sameness.readings import Reading, meaning_text
from sameness.version import ExampleSet

if TYPE_CHECKING:
    from packages.sameness.tests.conftest import Readings

pytestmark = pytest.mark.anyio


class Vectors:
    """A vector per first word: words named in ``axes`` lie on their own axis, others say nothing."""

    def __init__(self, axes: dict[str, Vector], fails: ModelError | None = None) -> None:
        self.axes = axes
        self.fails = fails
        self.asked: list[Sequence[Reading]] = []

    async def vectors(self, readings: Sequence[Reading]) -> Result[tuple[Vector | None, ...], ModelError]:
        self.asked.append(readings)
        if self.fails:
            return Err(self.fails)
        return Ok(tuple(self.axes.get(meaning_text(each).untrusted_str().split(" ")[0]) for each in readings))


AXES: dict[str, Vector] = {"north": (1.0, 0.0), "east": (0.0, 1.0), "northeast": (1.0, 1.0), "south": (-1.0, 0.0)}


async def test_the_nearest_come_first_and_ties_go_by_id(readings: "Readings") -> None:
    pairs = ExampleSet(
        (
            readings.pair("d-south", "south a", "south b"),
            readings.pair("c-east", "east a", "south c"),
            readings.pair("b-northeast", "northeast a", "south d"),
            readings.pair("a-east", "south e", "east b"),
        )
    )
    vectors = Vectors(AXES)
    port: ReadingVectors = vectors
    picked = await pick_examples(pairs, [readings.report("east case")], port, limit=3)
    assert picked == Ok((pairs.pairs[0], pairs.pairs[2], pairs.pairs[1])), "a-east, c-east, then b-northeast"
    two_cases = [readings.report("east case"), readings.report("south case")]
    assert await pick_examples(pairs, two_cases, port, limit=4) == Ok(pairs.pairs), "all at 0 from one of the two"


async def test_a_reading_without_a_vector_is_farthest(readings: "Readings") -> None:
    pairs = ExampleSet((readings.pair("a", "silent a", "silent b"), readings.pair("b", "northeast a", "northeast b")))
    picked = await pick_examples(pairs, [readings.report("north case")], Vectors(AXES), limit=2)
    assert picked == Ok((pairs.pairs[1], pairs.pairs[0])), "northeast is near, silence counts as 1"


async def test_never_the_case_itself(readings: "Readings") -> None:
    pairs = ExampleSet((readings.pair("a", "east a", "east case"), readings.pair("b", "south a", "south b")))
    picked = await pick_examples(pairs, [readings.report("east case")], Vectors(AXES), limit=2)
    assert picked == Ok((pairs.pairs[1],))


async def test_nothing_is_asked_with_no_examples_or_no_room(readings: "Readings") -> None:
    vectors = Vectors(AXES, fails="unavailable")
    case = [readings.report("east case")]
    assert await pick_examples(ExampleSet(()), case, vectors, limit=4) == Ok(())
    assert await pick_examples(ExampleSet((readings.pair("a", "x", "y"),)), case, vectors, limit=0) == Ok(())
    assert vectors.asked == []
    assert await pick_examples(ExampleSet((readings.pair("a", "x", "y"),)), case, vectors, limit=1) == Err(
        "unavailable"
    )
