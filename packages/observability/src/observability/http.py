"""``GET /metrics`` (Prometheus text format) and ``GET /healthz`` (liveness: the process answers; never reflects an
event, a dependency or a backlog, rule 5)."""

from fastapi import APIRouter, Response

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """The process's Prometheus registry."""
    raise NotImplementedError


@router.get("/healthz", include_in_schema=False)
async def healthz() -> Response:
    """200 while the process serves requests."""
    raise NotImplementedError
