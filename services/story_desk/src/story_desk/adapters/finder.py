"""The tables finder (``story_desk.ports.CandidateFinder``): pgvector over the stories' lead vectors, and subject and
alias search, in Story desk's own database and transaction, so its mark is always current."""

import logging
from dataclasses import dataclass
from typing import Final, final

from sqlalchemy import ColumnElement, case, exists, false, func, literal, select, union
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from contracts.ids import StoryId
from models.port import Vector
from persistence.sqlalchemy.audit import restamped
from primitives.fingerprint import Fingerprint, fingerprint_of_parts
from sameness.readings import ReportReading, SubjectId
from story_desk.adapters.tables import PlacementRow, StorySubjectRow, StoryVectorRow, SubjectAliasRow, SubjectRow
from story_desk.domain.placement import IndexMark
from story_desk.ports import Candidates

_LOG: Final = logging.getLogger(__name__)

_REGEX_SIGNS: Final = r"([!$()*+.:<=>?\[\\\]^{|}-])"
"""What a name has to have escaped to be matched as itself in a Postgres regular expression."""
_WORD: Final = "[[:alnum:]_]"


@final
@dataclass(frozen=True, slots=True)
class FinderSettings:
    embed_model: str
    """The vectors' model: only vectors of one model are compared."""
    limit: int
    """At most this many stories by meaning, and at most this many more sharing a subject."""
    max_distance: float
    """Cosine distance: a story farther away than this is not offered by meaning."""

    @property
    def fingerprint(self) -> Fingerprint:
        """The tables finder's under these settings: ``TablesFinder.fingerprint``."""
        return fingerprint_of_parts("tables", "1", self.embed_model, str(self.limit), str(self.max_distance))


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
        self._session = session
        self._settings = settings
        self._fingerprint = settings.fingerprint

    @property
    def fingerprint(self) -> Fingerprint:
        return self._fingerprint

    async def candidates(self, report: ReportReading, vector: Vector | None) -> Candidates:
        settings, row = self._settings, StoryVectorRow
        if vector is not None:
            comparable = func.vector_dims(row.vector) == len(vector)
            if await self._session.scalar(select(exists().where(row.model == settings.embed_model, ~comparable))):
                _LOG.warning(
                    "stories with a vector of another length than %s's %s now are not compared: the endpoint has "
                    "another model under that name",
                    settings.embed_model,
                    len(vector),
                )
            # A distance between two lengths is an error, and only CASE says what is worked out first.
            distance: ColumnElement[float] = case((comparable, row.vector.cosine_distance(list(vector))))
            near = select(row.story_id, distance.label("distance")).where(
                row.model == settings.embed_model, distance <= settings.max_distance
            )
        else:
            near = select(row.story_id, literal(0.0).label("distance")).where(false())
        meaning = near.order_by("distance", row.story_id).limit(settings.limit).cte("meaning")

        said = literal(
            "\n".join(each.untrusted_str() for each in (*report.titles, *([report.text] if report.text else [])))
        )
        named = union(
            select(SubjectRow.subject_id).where(said.op("~*", is_comparison=True)(_as_word(SubjectRow.name))),
            select(SubjectAliasRow.subject_id).where(
                said.op("~*", is_comparison=True)(_as_word(SubjectAliasRow.alias))
            ),
        ).cte("named")
        placed = func.max(PlacementRow.position)
        about = (
            select(StorySubjectRow.story_id, placed.label("placed"))
            .outerjoin(PlacementRow, PlacementRow.story_id == StorySubjectRow.story_id)
            .where(
                StorySubjectRow.subject_id.in_(select(named.c.subject_id)),
                StorySubjectRow.story_id.not_in(select(meaning.c.story_id)),
            )
            .group_by(StorySubjectRow.story_id)
            .order_by(placed.desc().nulls_last(), StorySubjectRow.story_id)
            .limit(settings.limit)
            .cte("about")
        )
        # One statement, so the mark and the answer are of one snapshot.
        found = await self._session.execute(
            select(
                select(func.coalesce(func.max(PlacementRow.position), 0)).scalar_subquery(),
                select(
                    func.array_agg(aggregate_order_by(meaning.c.story_id, meaning.c.distance, meaning.c.story_id))
                ).scalar_subquery(),
                select(
                    func.array_agg(
                        aggregate_order_by(about.c.story_id, about.c.placed.desc().nulls_last(), about.c.story_id)
                    )
                ).scalar_subquery(),
                select(func.array_agg(aggregate_order_by(named.c.subject_id, named.c.subject_id))).scalar_subquery(),
                select(func.min(meaning.c.distance)).scalar_subquery(),
            )
        )
        mark, by_meaning, by_subject, subjects, nearest = found.one()
        return Candidates(
            stories=tuple(StoryId(each) for each in (*(by_meaning or ()), *(by_subject or ()))),
            subjects=tuple(SubjectId(each) for each in subjects or ()),
            mark=IndexMark(mark),
            finder=self._fingerprint,
            nearest=nearest,
        )

    async def still_holds(self, report: ReportReading, vector: Vector | None, answer: Candidates) -> bool:
        """The same query again; equal when the story ids and subject ids are the same sets."""
        now = await self.candidates(report, vector)
        return (set(now.stories), set(now.subjects)) == (set(answer.stories), set(answer.subjects))

    async def recorded(self, story_id: StoryId, lead_vector: Vector) -> None:
        kept = insert(StoryVectorRow).values(
            story_id=story_id, vector=list(lead_vector), model=self._settings.embed_model
        )
        replaced = {name: kept.excluded[name] for name in ("vector", "model")}
        await self._session.execute(
            kept.on_conflict_do_update(index_elements=[StoryVectorRow.story_id], set_=replaced | restamped(kept))
        )

    async def embedding_models(self) -> frozenset[str]:
        return frozenset(await self._session.scalars(select(StoryVectorRow.model).distinct()))


def _as_word(name: ColumnElement[str] | InstrumentedAttribute[str]) -> ColumnElement[str]:
    """A pattern matching ``name`` as written, case aside, where no letter, digit or ``_`` goes on either side."""
    escaped = func.regexp_replace(name, _REGEX_SIGNS, r"\\\1", "g")
    return func.concat(f"(?<!{_WORD})", escaped, f"(?!{_WORD})")
