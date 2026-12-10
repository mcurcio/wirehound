"""``POST /v1/fetch``: always 200 with ``FetchResponse``; a request failing its schema is FastAPI's 422."""

import logging
from typing import Annotated, Final

from fastapi import APIRouter, Body, Depends, FastAPI, Request
from prometheus_client import Counter

from contracts.internal.fetch import (
    FetchError,
    FetchFailed,
    FetchOk,
    FetchRequest,
    FetchResponse,
    FetchResult,
    Unparseable,
)
from fetcher.adapters.isolation import where
from fetcher.app.fetch import FetchUseCase
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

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
    match await _outcome(request, use_case):
        case Ok(value=result):
            _FETCHES.labels(request.kind, "ok").inc()
            return FetchOk(result=result)
        case Err(error=error):
            _FETCHES.labels(request.kind, error.kind).inc()
            return FetchFailed(error=error)


async def _outcome(request: FetchRequest, use_case: FetchUseCase) -> Result[FetchResult, FetchError]:
    """The fetch, whatever the site made it raise: any other answer than an outcome is asked for again without end, and
    every event behind it waits."""
    try:
        return await use_case.fetch(request)
    except Exception as error:
        _LOG.error("a %s fetch broke: %s", request.kind, where(error))
        return Err(Unparseable())


def install(app: FastAPI, use_case: FetchUseCase) -> None:
    """Mount :data:`router` on ``app`` and bind ``use_case`` for :func:`current_use_case`."""
    app.state.use_case = use_case
    app.include_router(router)
