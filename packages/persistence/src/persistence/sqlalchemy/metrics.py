"""Waiting work on ``/metrics`` (the liveness signal of work a domain failure left behind).

Read from the table at each scrape, never kept beside it: several pods serve one database, so a count kept in a pod
would drift from what is held. Every pod reports the same figures; a query over them takes ``max``, not ``sum``."""

import asyncio
import math
from typing import Final

from prometheus_client import Gauge
from sqlalchemy import func, select

from persistence.sqlalchemy.database import Database, database_errors
from persistence.sqlalchemy.tables import SharedTables
from primitives.errors import Unavailable

_PARKED: Final = Gauge("waiting_work_parked", "Subjects parked and still to be resumed (NaN: database unreachable)")
_OLDEST: Final = Gauge("waiting_work_oldest_age_seconds", "Age of the oldest parked subject; 0 when none is parked")
_LOST: Final = Gauge("waiting_work_lost", "Subjects given up after their last attempt, kept for an operator")

_READ_SECONDS: Final = 3.0
"""Bound on the read, under a scraper's own timeout: the rest of ``/metrics`` matters most when the database hangs."""


class WaitingWorkMetrics:
    """One service's waiting work. Its ``main`` passes :meth:`refresh` to ``observability.http.refresh_on_scrape``."""

    def __init__(self, database: Database, tables: SharedTables) -> None:
        self._database = database
        self._table = tables.waiting_work

    async def refresh(self) -> None:
        """Set the gauges from the table; ``NaN`` when it cannot be read, never the last figures."""
        try:
            async with asyncio.timeout(_READ_SECONDS):
                parked, oldest, lost = await self._read()
        except (Unavailable, TimeoutError):
            parked = oldest = lost = math.nan
        _PARKED.set(parked)
        _OLDEST.set(oldest)
        _LOST.set(lost)

    async def _read(self) -> tuple[float, float, float]:
        held = self._table.c
        waiting = held.lost.is_(False)
        age = func.extract("epoch", func.statement_timestamp() - func.min(held.created_at).filter(waiting))
        figures = select(func.count().filter(waiting), func.coalesce(age, 0), func.count().filter(held.lost))
        with database_errors():
            async with self._database.sessions() as session:
                parked, oldest, lost = (await session.execute(figures)).one()
        return float(parked), float(oldest), float(lost)
