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
    "story_desk_items_without_story",
    "Items seen over an hour ago that have no story, by age: news, or old (NaN: database unreachable)",
    ["age"],
)
_TO_PLACE: Final = Gauge(
    "story_desk_items_to_place",
    "Items held and never tried, or as good as that after an outage of the models, by age: a tick places one"
    " (NaN: database unreachable)",
    ["age"],
)
_NEWEST_STORY: Final = Gauge(
    "story_desk_newest_story_timestamp_seconds", "When the newest story was founded; 0 when there is none"
)

_LATE: Final = timedelta(hours=1)


class StoryDeskMetrics:
    """``main`` passes :meth:`refresh` to ``observability.http.refresh_on_scrape``."""

    def __init__(self, database: Database, old_after: timedelta) -> None:
        """``old_after``: ``domain.pace.Pace.old_after``."""
        self._database = database
        self._old_after = old_after

    async def refresh(self) -> None:
        now = func.statement_timestamp()
        first_seen = func.min(HeldSightingRow.sighted_at)
        late = (
            select(HeldSightingRow.item_id, first_seen.label("at"))
            .where(~exists().where(MemberRow.item_id == HeldSightingRow.item_id))
            .group_by(HeldSightingRow.item_id)
            .having(first_seen < now - _LATE)
            .subquery()
        )
        untried = untried_items().subquery()
        figures = select(
            *(
                select(func.count()).select_from(items).where(of_age).scalar_subquery()
                for items in (late, untried)
                for of_age in (items.c.at >= now - self._old_after, items.c.at < now - self._old_after)
            ),
            select(func.coalesce(func.extract("epoch", func.max(StoryRow.created_at)), 0)).scalar_subquery(),
        )
        late_news, late_old, news, old, founded = await read_figures(self._database, figures, count=5)
        _WITHOUT_STORY.labels("news").set(late_news)
        _WITHOUT_STORY.labels("old").set(late_old)
        _TO_PLACE.labels("news").set(news)
        _TO_PLACE.labels("old").set(old)
        _NEWEST_STORY.set(founded)
