"""``GET /feed.atom`` (M1). Later milestones add ``/v1/candidates``, ``/v1/claims`` (M3), ``/v1/answers`` (M4),
``/c/{token}`` (M5) here."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from consumer_api.app.feed import FeedQuery
from consumer_api.ports import ConsumerDirectory

basic = HTTPBasic(realm="news")


async def current_feed_query(request: Request) -> FeedQuery:
    raise NotImplementedError


async def current_directory(request: Request) -> ConsumerDirectory:
    raise NotImplementedError


router = APIRouter()


@router.get(
    "/feed.atom",
    response_class=Response,
    responses={
        200: {"content": {"application/atom+xml": {}}, "description": "The feed"},
        304: {"description": "Not modified (``If-None-Match`` matched the ``ETag``)"},
        401: {"description": "No or wrong credential, or a credential without scope ``feed``"},
        503: {"description": "The view's database is unavailable"},
    },
)
async def get_feed(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    query: Annotated[FeedQuery, Depends(current_feed_query)],
    directory: Annotated[ConsumerDirectory, Depends(current_directory)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    raise NotImplementedError
