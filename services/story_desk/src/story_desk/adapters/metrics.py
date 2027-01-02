"""Story desk's liveness signals on ``/metrics``, read from the database at each scrape: several pods serve one
database, and what matters is what is held, not what one of them has done."""

from datetime import timedelta
from typing import Final

from prometheus_client import Gauge
from sqlalchemy import exists, func, select

from persistence.sqlalchemy.database import Database
from persistence.sqlalchemy.metrics import read_figures
from story_desk.adapters.repositories import untried_items
from story_desk.adapters.tables import HeldSightingRow, MemberRow, StoryRow

_WITHOUT_STORY: Final = Gauge(
    "story_desk_items_without_story", "Items seen over an hour ago that have no story (NaN: database unreachable)"
)
_TO_PLACE: Final = Gauge(
    "story_desk_items_to_place",
    "Items held and never tried, or as good as that after an outage of the models: a tick places one"
    " (NaN: database unreachable)",
)
_NEWEST_STORY: Final = Gauge(
    "story_desk_newest_story_timestamp_seconds", "When the newest story was founded; 0 when there is none"
)

_LATE: Final = timedelta(hours=1)


class StoryDeskMetrics:
    """``main`` passes :meth:`refresh` to ``observability.http.refresh_on_scrape``."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def refresh(self) -> None:
        late = (
            select(HeldSightingRow.item_id)
            .where(~exists().where(MemberRow.item_id == HeldSightingRow.item_id))
            .group_by(HeldSightingRow.item_id)
            .having(func.min(HeldSightingRow.sighted_at) < func.statement_timestamp() - _LATE)
            .subquery()
        )
        newest = select(func.coalesce(func.extract("epoch", func.max(StoryRow.created_at)), 0)).scalar_subquery()
        untried = select(func.count()).select_from(untried_items().order_by(None).subquery()).scalar_subquery()
        figures = select(func.count(), newest, untried).select_from(late)
        without, founded, to_place = await read_figures(self._database, figures, count=3)
        _WITHOUT_STORY.set(without)
        _NEWEST_STORY.set(founded)
        _TO_PLACE.set(to_place)
