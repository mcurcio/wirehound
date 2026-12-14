"""The reading-vectors adapter: the embedding model behind a cache that never wins over it."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select

from checked_line.untrusted import UntrustedText
from persistence.sqlalchemy.database import Database
from primitives.result import Err, Ok
from sameness.readings import ReportReading
from story_desk.adapters.tables import ReadingVectorRow
from story_desk.adapters.vectors import CachedReadingVectors

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Kit, Units

pytestmark = pytest.mark.anyio


def reading(kit: "Kit", title: str) -> ReportReading:
    return ReportReading(titles=(UntrustedText(title),) if title else (), text=None, readable=False, seen=kit.now)


async def stored(database: Database) -> int:
    async with database.sessions() as session:
        return await session.scalar(select(func.count()).select_from(ReadingVectorRow)) or 0


async def test_missing_vectors_are_asked_once_and_kept(units: "Units", kit: "Kit", database: Database) -> None:
    models = kit.Models()
    vectors = CachedReadingVectors(models=models, units=units, embed_model="embed-1")
    asked = [reading(kit, "Quillmark 4.2"), reading(kit, ""), reading(kit, "Tarnfield 1.8")]

    first = await vectors.vectors(asked)
    assert models.embedded == ["Quillmark 4.2", "Tarnfield 1.8"], "nothing is asked to embed nothing"
    assert await stored(database) == 2
    again = await vectors.vectors(asked)
    assert models.embedded == ["Quillmark 4.2", "Tarnfield 1.8"], "the second answer is the cache's"
    assert again == first
    assert isinstance(first, Ok)
    assert first.value[1] is None
    assert first.value[0] != first.value[2]

    other = CachedReadingVectors(models=models, units=units, embed_model="embed-2")
    await other.vectors(asked[:1])
    assert models.embedded[-1] == "Quillmark 4.2", "a cache is one model's"


async def test_a_failed_embedding_keeps_nothing(units: "Units", kit: "Kit", database: Database) -> None:
    vectors = CachedReadingVectors(models=kit.Models(fails="unanswered"), units=units, embed_model="embed-1")
    assert await vectors.vectors([reading(kit, "Quillmark 4.2")]) == Err("unanswered")
    assert await stored(database) == 0
