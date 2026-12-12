"""The reading-vectors adapter (``sameness.examples.ReadingVectors``): the embedding model behind a cache in
``reading_vectors``, by model and reading fingerprint (module page, "Story desk · vectors")."""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, final

from models.port import ModelError, ModelPort, Vector
from persistence.ports import Actor, CommandCause, UnitOfWork
from primitives.fingerprint import Fingerprint
from primitives.result import Err, Ok, Result
from sameness.readings import Reading, meaning_text, reading_fingerprint

if TYPE_CHECKING:
    from story_desk.adapters.repositories import SqlStoryDeskScope

_VECTORS: Final = Actor("story-desk", CommandCause("vectors"))


@final
class CachedReadingVectors:
    """Satisfies ``sameness.examples.ReadingVectors``.

    One short read transaction for the cached vectors; one ``models.embed`` call for the missing ones (their
    ``meaning_text``, in one request, outside any transaction); one short write transaction storing them (actor
    ``story-desk/command:vectors``; a row another call stored meanwhile is left as it is). A reading whose meaning text
    is empty answers ``None`` and is neither asked nor stored. A failed embedding stores nothing and answers its
    ``ModelError``. With the cache empty every answer is the model's: the cache never wins.

    ``units`` is Story desk's own over Postgres (``SqlStoryDeskScope``): the cache is a table of the desk's database,
    not a port of its records."""

    def __init__(self, *, models: ModelPort, units: "UnitOfWork[SqlStoryDeskScope]", embed_model: str) -> None:
        self._models = models
        self._units = units
        self._model = embed_model

    async def vectors(self, readings: Sequence[Reading]) -> Result[tuple[Vector | None, ...], ModelError]:
        said = [(reading_fingerprint(reading), meaning_text(reading)) for reading in readings]
        wanted = {key: text for key, text in said if text.untrusted_str()}
        if not wanted:
            return Ok(tuple(None for _ in said))
        held = await self._units.run(_VECTORS, lambda scope: scope.reading_vectors.held(self._model, sorted(wanted)))
        missing = [key for key in wanted if key not in held]
        if missing:
            match await self._models.embed([wanted[key] for key in missing]):
                case Err() as failed:
                    return failed
                case Ok(value=found) if len(found) == len(missing):
                    made: dict[Fingerprint, Vector] = dict(zip(missing, found, strict=True))
                case Ok():
                    return Err("malformed")
            await self._units.run(_VECTORS, lambda scope: scope.reading_vectors.keep(self._model, made))
            held |= made
        return Ok(tuple(held[key] if key in wanted else None for key, _ in said))
