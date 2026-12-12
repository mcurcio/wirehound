"""The reading-vectors adapter (``sameness.examples.ReadingVectors``): the embedding model behind a cache in
``reading_vectors``, by model and reading fingerprint (module page, "Story desk · vectors")."""

from collections.abc import Sequence
from typing import final

from models.port import ModelError, ModelPort, Vector
from persistence.ports import UnitOfWork
from primitives.result import Result
from sameness.readings import Reading
from story_desk.ports import StoryDeskScope


@final
class CachedReadingVectors:
    """Satisfies ``sameness.examples.ReadingVectors``.

    One short read transaction for the cached vectors; one ``models.embed`` call for the missing ones (their
    ``meaning_text``, in one request, outside any transaction); one short write transaction storing them (actor
    ``story-desk/command:vectors``; a row another call stored meanwhile is left as it is). A reading whose meaning text
    is empty answers ``None`` and is neither asked nor stored. A failed embedding stores nothing and answers its
    ``ModelError``. With the cache empty every answer is the model's: the cache never wins."""

    def __init__(self, *, models: ModelPort, units: UnitOfWork[StoryDeskScope], embed_model: str) -> None:
        raise NotImplementedError

    async def vectors(self, readings: Sequence[Reading]) -> Result[tuple[Vector | None, ...], ModelError]:
        raise NotImplementedError
