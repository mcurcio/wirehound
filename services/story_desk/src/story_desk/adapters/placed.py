"""The placement log read back for ``app.placing_report``: each placement with its distance from the one story it was
offered, worked out from the vectors kept (``reading_vectors``, ``story_vectors``). A story's vector is the one it has
now: where its lead has changed since, the distance is not the one the finder saw."""

from typing import Final, Literal, cast
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from contracts.ids import ItemId
from persistence.sqlalchemy.database import Database, database_errors
from sameness.readings import ReportReading, reading_fingerprint
from story_desk.adapters.repositories import SqlHeldItems
from story_desk.adapters.tables import PlacementRow, ReadingVectorRow, StoryRow, StoryVectorRow
from story_desk.app.placing_report import Placed

_ONE: Final = 1


async def placed(database: Database, embed_model: str) -> list[Placed]:
    """The whole log, oldest first. Reads only; ``primitives.errors.Unavailable`` when the database cannot be
    reached."""
    with database_errors():
        async with database.sessions() as session:
            rows = (await session.scalars(select(PlacementRow).order_by(PlacementRow.position))).all()
            return [
                Placed(
                    day=row.created_at.date(),
                    outcome=cast("Literal['joined', 'founded']", row.outcome),
                    offered=len(row.offered_stories),
                    distance=await _distance(session, row, embed_model) if len(row.offered_stories) == _ONE else None,
                    judged=row.joined_within is None,
                )
                for row in rows
            ]


async def _distance(session: AsyncSession, row: PlacementRow, embed_model: str) -> float | None:
    """``Placed.distance``: of the reading placed, which is the item's as held now unless it has changed since."""
    item = await SqlHeldItems(session).both_halves(ItemId(row.item_id))
    if item is None or item.evidence.revision != row.revision:
        return None
    placed_reading = reading_fingerprint(item.reading())
    offered = await session.get(StoryRow, UUID(row.offered_stories[0]))
    if offered is None:
        return None
    lead = reading_fingerprint(ReportReading.model_validate(offered.lead_reading))
    if (offered.lead_item_id, lead) == (row.item_id, placed_reading):
        return None  # it gives the story its words, so the story's vector is its own
    story, reading = StoryVectorRow, ReadingVectorRow
    # Of two lengths there is no distance, and only CASE says what is worked out first.
    comparable = func.vector_dims(story.vector) == func.vector_dims(reading.vector)
    return await session.scalar(
        select(case((comparable, story.vector.cosine_distance(reading.vector))))
        .join(reading, reading.model == story.model)
        .where(
            story.story_id == offered.story_id,
            story.model == embed_model,
            reading.reading == placed_reading,
        )
    )
