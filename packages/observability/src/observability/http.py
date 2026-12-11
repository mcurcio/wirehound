"""``GET /metrics`` (Prometheus text format) and ``GET /healthz`` (liveness: the process answers; never reflects an
event, a dependency or a backlog, rule 5)."""

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

type Refresh = Callable[[], Awaitable[None]]
"""Sets gauges from state held outside the process. It bounds its own time and reports an unreachable source in its
gauges; it never raises for one, so the process's other metrics are always served."""

router = APIRouter()


def refresh_on_scrape(app: FastAPI, refresh: Refresh) -> None:
    """Run ``refresh`` before each ``GET /metrics`` of ``app``: for a gauge read from its source, not counted here."""
    app.state.scrape_refreshes = (*getattr(app.state, "scrape_refreshes", ()), refresh)


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """The process's Prometheus registry."""
    refreshes: tuple[Refresh, ...] = getattr(request.app.state, "scrape_refreshes", ())
    for refresh in refreshes:
        await refresh()
    return Response(generate_latest(), headers={"content-type": CONTENT_TYPE_LATEST})


@router.get("/healthz", include_in_schema=False)
async def healthz() -> Response:
    """200 while the process serves requests."""
    return Response(status_code=200)
