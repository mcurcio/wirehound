"""The tables finder (``story_desk.ports.CandidateFinder``): pgvector over the stories' lead vectors, and subject and
alias search, in Story desk's own database and transaction, so its mark is always current (system page, store A)."""

from dataclasses import dataclass
from typing import final

from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import StoryId
from models.port import Vector
from primitives.fingerprint import Fingerprint
from sameness.readings import ReportReading
from story_desk.ports import Candidates


@final
@dataclass(frozen=True, slots=True)
class FinderSettings:
    embed_model: str
    """The vectors' model: only vectors of one model are compared."""
    limit: int
    """At most this many stories by meaning, and at most this many more sharing a subject."""
    max_distance: float
    """Cosine distance: a story farther away than this is not offered by meaning."""


@final
class TablesFinder:
    """Satisfies ``story_desk.ports.CandidateFinder``.

    - By meaning: the ``limit`` stories nearest ``vector`` in ``story_vectors`` of ``embed_model``, none farther than
      ``max_distance``, the nearest first; every held vector is compared (no approximate index: vectors of one model
      can still differ in length when an endpoint changes model under one name; those are skipped with a warning).
    - By subject: subjects whose name or an alias occurs in the report's titles or text, case-insensitive, at word
      boundaries; then up to ``limit`` stories about them, the most recently placed first, not already found.
    - ``mark``: the newest ``placements.position``, read in the same statement snapshot, 0 for none.
    - ``fingerprint``: ``fingerprint_of_parts("tables", "1", embed_model, str(limit), str(max_distance))``."""

    def __init__(self, session: AsyncSession, settings: FinderSettings) -> None:
        raise NotImplementedError

    @property
    def fingerprint(self) -> Fingerprint:
        raise NotImplementedError

    async def candidates(self, report: ReportReading, vector: Vector | None) -> Candidates:
        raise NotImplementedError

    async def still_holds(self, report: ReportReading, vector: Vector | None, answer: Candidates) -> bool:
        """The same query again; equal when the story ids and subject ids are the same sets."""
        raise NotImplementedError

    async def recorded(self, story_id: StoryId, lead_vector: Vector) -> None:
        raise NotImplementedError

    async def embedding_models(self) -> frozenset[str]:
        raise NotImplementedError
