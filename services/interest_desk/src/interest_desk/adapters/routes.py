"""The author's routes (scope ``author``): ``GET`` and ``PUT /v1/profile``, ``POST`` and ``GET /v1/feedback``."""

from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import SecretStr

from contracts.ids import ConsumerName
from contracts.published import Feedback, Profile, ProfileDraft, ProfileWritten
from interest_desk.app.author import Author, Conflict
from logins import ConfiguredLogins
from primitives.errors import Unavailable

AUTHOR: Final = "author"
"""The one scope the Interest desk serves."""

_REALM: Final = "interest"
basic = HTTPBasic(realm=_REALM)


def install(app: FastAPI, *, author: Author, logins: ConfiguredLogins) -> None:
    app.state.author = author
    app.state.logins = logins
    app.include_router(router)


async def current_author(request: Request) -> Author:
    author: Author = request.app.state.author
    return author


async def signed_in(request: Request, credentials: Annotated[HTTPBasicCredentials, Depends(basic)]) -> ConsumerName:
    """The author's name, or 401: no or a wrong credential, or one without scope ``author``."""
    logins: ConfiguredLogins = request.app.state.logins
    found = logins.by_basic(credentials.username, SecretStr(credentials.password))
    if found is None or found.scope != AUTHOR:
        raise HTTPException(401, "unauthorized", headers={"www-authenticate": f'Basic realm="{_REALM}"'})
    return found.name


router = APIRouter()

_UNAVAILABLE: Final[dict[int | str, dict[str, object]]] = {
    401: {"description": "No or wrong credential, or a credential without scope ``author``"},
    503: {"description": "The desk's database is unavailable"},
}


@router.get("/v1/profile", responses={404: {"description": "No profile yet"}, **_UNAVAILABLE})
async def get_profile(
    name: Annotated[ConsumerName, Depends(signed_in)], author: Annotated[Author, Depends(current_author)]
) -> Profile:
    """The profile in force."""
    try:
        profile = await author.profile(name)
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
    if profile is None:
        raise HTTPException(404, "no profile yet")
    return profile


@router.put(
    "/v1/profile",
    responses={409: {"description": "``basedOn`` names another version than the one in force"}, **_UNAVAILABLE},
)
async def put_profile(
    draft: ProfileDraft,
    name: Annotated[ConsumerName, Depends(signed_in)],
    author: Annotated[Author, Depends(current_author)],
    dry_run: Annotated[bool, Query(alias="dry-run", description="Answer what it would change; store nothing")] = False,
) -> ProfileWritten:
    """Replace the profile. The answer names the changes an install may gate behind a person's approval."""
    try:
        written = await author.write(name, draft, dry_run=dry_run)
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
    if isinstance(written, Conflict):
        raise HTTPException(409, {"current": written.current})
    return written


@router.post("/v1/feedback", status_code=204, responses=_UNAVAILABLE)
async def post_feedback(
    feedback: Feedback,
    name: Annotated[ConsumerName, Depends(signed_in)],
    author: Annotated[Author, Depends(current_author)],
) -> Response:
    """Keep what the reader said about a story. Stored and served back, never applied."""
    try:
        await author.record(name, feedback)
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
    return Response(status_code=204)


@router.get("/v1/feedback", responses=_UNAVAILABLE)
async def get_feedback(
    name: Annotated[ConsumerName, Depends(signed_in)],
    author: Annotated[Author, Depends(current_author)],
    said_since: Annotated[datetime, Query(alias="since", description="Feedback said at this time or later")],
) -> list[Feedback]:
    """The feedback said since ``since``, the earliest first (at most ``app.author.MAX_FEEDBACK``)."""
    if said_since.tzinfo is None:
        raise HTTPException(400, "since needs its offset")
    try:
        return list(await author.feedback(name, said_since))
    except Unavailable:
        raise HTTPException(503, "unavailable") from None
