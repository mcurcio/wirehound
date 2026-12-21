"""``GET /feed.atom`` and ``GET /interest.atom`` (scope ``feed``), ``GET /v1/stories`` and ``GET /v1/stories/{id}``
(scope ``deliver``). Later milestones add ``/v1/candidates``, ``/v1/claims`` (M3), ``/v1/answers`` (M4),
``/c/{token}`` (M5) here."""

from datetime import datetime
from typing import Annotated, Final, assert_never

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from prometheus_client import Gauge
from pydantic import SecretStr

from consumer_api.app.feed import FeedDocument, FeedQuery, NotModified
from consumer_api.app.stories import MAX_PAGE, BadCursor, StoriesQuery, place_of, since
from consumer_api.ports import ConsumerDirectory
from contracts.ids import StoryId
from contracts.published import ReportedStory, StoriesPage
from primitives.clock import Clock
from primitives.errors import Unavailable

_REALM: Final = "news"
basic = HTTPBasic(realm=_REALM)

_FEED_FETCHED: Final = Gauge(
    "feed_last_fetched_timestamp_seconds", "When a consumer last fetched the feed (a 304 counts: the reader is alive)"
)


def install(
    app: FastAPI,
    *,
    query: FeedQuery,
    interest: FeedQuery,
    stories: StoriesQuery,
    directory: ConsumerDirectory,
    clock: Clock,
) -> None:
    """Mount :data:`router` on ``app`` and bind what its dependencies answer. ``interest`` answers
    ``/interest.atom``."""
    app.state.feed_query = query
    app.state.interest_query = interest
    app.state.stories_query = stories
    app.state.consumer_directory = directory
    app.state.clock = clock
    app.include_router(router)


async def current_feed_query(request: Request) -> FeedQuery:
    query: FeedQuery = request.app.state.feed_query
    return query


async def current_interest_query(request: Request) -> FeedQuery:
    query: FeedQuery = request.app.state.interest_query
    return query


async def current_stories_query(request: Request) -> StoriesQuery:
    query: StoriesQuery = request.app.state.stories_query
    return query


async def current_directory(request: Request) -> ConsumerDirectory:
    directory: ConsumerDirectory = request.app.state.consumer_directory
    return directory


async def current_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


router = APIRouter()


_FEED_RESPONSES: Final[dict[int | str, dict[str, object]]] = {
    200: {"content": {"application/atom+xml": {}}, "description": "The feed"},
    304: {"description": "Not modified (``If-None-Match`` matched the ``ETag``)"},
    401: {"description": "No or wrong credential, or a credential without scope ``feed``"},
    503: {"description": "The view's database is unavailable"},
}


@router.get("/feed.atom", response_class=Response, responses=_FEED_RESPONSES)
async def get_feed(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    query: Annotated[FeedQuery, Depends(current_feed_query)],
    directory: Annotated[ConsumerDirectory, Depends(current_directory)],
    clock: Annotated[Clock, Depends(current_clock)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """Every story."""
    return await _feed(credentials, query, directory, clock, if_none_match)


@router.get("/interest.atom", response_class=Response, responses=_FEED_RESPONSES)
async def get_interest_feed(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    query: Annotated[FeedQuery, Depends(current_interest_query)],
    directory: Annotated[ConsumerDirectory, Depends(current_directory)],
    clock: Annotated[Clock, Depends(current_clock)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """The stories the Interest desk kept."""
    return await _feed(credentials, query, directory, clock, if_none_match)


async def _feed(
    credentials: HTTPBasicCredentials,
    query: FeedQuery,
    directory: ConsumerDirectory,
    clock: Clock,
    if_none_match: str | None,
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


@router.get(
    "/v1/stories",
    responses={
        400: {"description": "A cursor this service did not give out, or both ``after`` and ``since``"},
        401: {"description": "No or wrong credential, or a credential without scope ``deliver``"},
        503: {"description": "The view's database is unavailable"},
    },
)
async def get_stories(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    query: Annotated[StoriesQuery, Depends(current_stories_query)],
    directory: Annotated[ConsumerDirectory, Depends(current_directory)],
    after: Annotated[str | None, Query(description="The ``next`` of the last page read")] = None,
    told_since: Annotated[
        datetime | None, Query(alias="since", description="Start at stories told at this time or later")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 100,
    kept: Annotated[bool, Query(description="Only the stories the Interest desk kept")] = False,
) -> StoriesPage:
    """The stories told after ``after`` (or since ``since``, or from the first), by ``told_at`` then id."""
    consumer = directory.by_basic(credentials.username, SecretStr(credentials.password))
    if consumer is None:
        raise _refused()
    if after is not None and told_since is not None:
        raise HTTPException(400, "after or since, not both")
    if told_since is not None and told_since.tzinfo is None:
        raise HTTPException(400, "since needs its offset")
    try:
        place = place_of(after) if after is not None else since(told_since)
        return await query.page(consumer, place, limit, kept_only=kept)
    except BadCursor:
        raise HTTPException(400, "not a cursor of this service") from None
    except PermissionError:
        raise _refused() from None
    except Unavailable:
        raise HTTPException(503, "unavailable") from None


@router.get(
    "/v1/stories/{story_id}",
    responses={
        401: {"description": "No or wrong credential, or a credential without scope ``deliver``"},
        404: {"description": "No such story in the view"},
        503: {"description": "The view's database is unavailable"},
    },
)
async def get_story(
    story_id: StoryId,
    credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    query: Annotated[StoriesQuery, Depends(current_stories_query)],
    directory: Annotated[ConsumerDirectory, Depends(current_directory)],
) -> ReportedStory:
    """One story, as ``/v1/stories`` reports it."""
    consumer = directory.by_basic(credentials.username, SecretStr(credentials.password))
    if consumer is None:
        raise _refused()
    try:
        story = await query.one(consumer, story_id)
    except PermissionError:
        raise _refused() from None
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
    if story is None:
        raise HTTPException(404, "no such story")
    return story


def _refused() -> HTTPException:
    """One answer for every refusal: it never says which part was wrong."""
    return HTTPException(401, "unauthorized", headers={"www-authenticate": f'Basic realm="{_REALM}"'})
