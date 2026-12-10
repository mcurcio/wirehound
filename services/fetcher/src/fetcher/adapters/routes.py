"""``POST /v1/fetch``: always 200 with ``FetchResponse``; a request failing its schema is FastAPI's 422."""

from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, FastAPI, Request
from prometheus_client import Counter

from contracts.internal.fetch import FetchFailed, FetchOk, FetchRequest, FetchResponse
from fetcher.app.fetch import FetchUseCase
from primitives.result import Err, Ok

_FETCHES: Final = Counter("fetcher_fetches", "Outside fetches by request kind and result kind", ["kind", "result"])
"""``result`` is ``ok`` or the ``FetchError``'s kind."""


async def current_use_case(request: Request) -> FetchUseCase:
    """FastAPI dependency: the use case bound in ``fetcher.main.create_app``."""
    use_case: FetchUseCase = request.app.state.use_case
    return use_case


router = APIRouter()


@router.post("/v1/fetch", response_model=FetchResponse)
async def post_fetch(
    request: Annotated[FetchRequest, Body()], use_case: Annotated[FetchUseCase, Depends(current_use_case)]
) -> FetchResponse:
    match await use_case.fetch(request):
        case Ok(value=result):
            _FETCHES.labels(request.kind, "ok").inc()
            return FetchOk(result=result)
        case Err(error=error):
            _FETCHES.labels(request.kind, error.kind).inc()
            return FetchFailed(error=error)


def install(app: FastAPI, use_case: FetchUseCase) -> None:
    """Mount :data:`router` on ``app`` and bind ``use_case`` for :func:`current_use_case`."""
    app.state.use_case = use_case
    app.include_router(router)
