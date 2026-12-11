"""``GET /feed.atom`` (M1). Later milestones add ``/v1/candidates``, ``/v1/claims`` (M3), ``/v1/answers`` (M4),
``/c/{token}`` (M5) here."""

from typing import Annotated, Final, assert_never

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from prometheus_client import Gauge
from pydantic import SecretStr

from consumer_api.app.feed import FeedDocument, FeedQuery, NotModified
from consumer_api.ports import ConsumerDirectory
from primitives.clock import Clock
from primitives.errors import Unavailable

_REALM: Final = "news"
basic = HTTPBasic(realm=_REALM)

_FEED_FETCHED: Final = Gauge(
    "feed_last_fetched_timestamp_seconds", "When a consumer last fetched the feed (a 304 counts: the reader is alive)"
)


def install(app: FastAPI, *, query: FeedQuery, directory: ConsumerDirectory, clock: Clock) -> None:
    """Mount :data:`router` on ``app`` and bind what its dependencies answer."""
    app.state.feed_query = query
    app.state.consumer_directory = directory
    app.state.clock = clock
    app.include_router(router)


async def current_feed_query(request: Request) -> FeedQuery:
    query: FeedQuery = request.app.state.feed_query
    return query


async def current_directory(request: Request) -> ConsumerDirectory:
    directory: ConsumerDirectory = request.app.state.consumer_directory
    return directory


async def current_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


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
    clock: Annotated[Clock, Depends(current_clock)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    consumer = directory.by_basic(credentials.username, SecretStr(credentials.password))
    if consumer is None:
        raise _refused()
    try:
        answer = await query.feed(consumer, if_none_match)
    except PermissionError:
        raise _refused() from None
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
    _FEED_FETCHED.set(clock.now().timestamp())
    match answer:
        case FeedDocument(body=body, etag=etag):
            return Response(body, media_type="application/atom+xml", headers={"etag": etag})
        case NotModified(etag=etag):
            return Response(status_code=304, headers={"etag": etag})
        case _:
            assert_never(answer)


def _refused() -> HTTPException:
    """One answer for every refusal: it never says which part was wrong."""
    return HTTPException(401, "unauthorized", headers={"www-authenticate": f'Basic realm="{_REALM}"'})
