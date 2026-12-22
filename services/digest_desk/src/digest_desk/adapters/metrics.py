"""Digest desk's spend on ``/metrics``, read from the database at each scrape: several pods share one day's allowance,
and what matters is what is counted, not what one of them has done. Every pod reports the same figure; a query over
them takes ``max``, not ``sum``."""

from typing import Final

from prometheus_client import Gauge
from sqlalchemy import Date, cast, func, select

from digest_desk.adapters.tables import AllowanceRow
from persistence.sqlalchemy.database import Database
from persistence.sqlalchemy.metrics import read_figures

_STATE_CALLS: Final = Gauge(
    "digest_desk_state_calls_today",
    "Digest-model calls counted against today's allowance, UTC; 0 before the first (NaN: database unreachable)",
)


class DigestDeskMetrics:
    """``main`` passes :meth:`refresh` to ``observability.http.refresh_on_scrape``."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def refresh(self) -> None:
        today = cast(func.timezone("UTC", func.statement_timestamp()), Date)
        counted = select(AllowanceRow.state_calls).where(AllowanceRow.day == today).scalar_subquery()
        (calls,) = await read_figures(self._database, select(func.coalesce(counted, 0)), count=1)
        _STATE_CALLS.set(calls)
