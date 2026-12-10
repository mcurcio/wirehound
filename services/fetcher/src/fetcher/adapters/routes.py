"""``POST /v1/fetch``: always 200 with ``FetchResponse``; a request failing its schema is FastAPI's 422."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Request

from contracts.internal.fetch import FetchRequest, FetchResponse
from fetcher.app.fetch import FetchUseCase


async def current_use_case(request: Request) -> FetchUseCase:
    """FastAPI dependency: the use case bound in ``fetcher.main.create_app``."""
    raise NotImplementedError


router = APIRouter()


@router.post("/v1/fetch", response_model=FetchResponse)
async def post_fetch(
    request: Annotated[FetchRequest, Body()], use_case: Annotated[FetchUseCase, Depends(current_use_case)]
) -> FetchResponse:
    raise NotImplementedError
