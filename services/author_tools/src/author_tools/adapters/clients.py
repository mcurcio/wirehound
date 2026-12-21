"""The two HTTP clients: Consumer API (login of scope ``deliver``) and the Interest desk (login of scope ``author``).
Any answer but the ones a route documents raises ``Unavailable`` naming the route and the status, never a body."""

from datetime import datetime
from typing import Final

import httpx
from pydantic import SecretStr, TypeAdapter

from author_tools.ports import Conflict
from contracts.ids import StoryId
from contracts.published import Feedback, Profile, ProfileDraft, ProfileWritten, ReportedStory, StoriesPage
from primitives.errors import Unavailable

_FEEDBACK: Final = TypeAdapter(tuple[Feedback, ...])


def client(base_url: str, user: str, password: SecretStr, *, timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        auth=httpx.BasicAuth(user, password.get_secret_value()),
        timeout=timeout_seconds,
    )


async def _send(http: httpx.AsyncClient, method: str, path: str, **options: object) -> httpx.Response:
    try:
        return await http.request(method, path, **options)  # type: ignore[arg-type]
    except httpx.HTTPError as error:
        raise Unavailable(f"{method} {path}: {type(error).__name__}") from None


def _unexpected(answer: httpx.Response) -> Unavailable:
    return Unavailable(f"{answer.request.method} {answer.request.url.path}: {answer.status_code}")


class HttpStories:
    """Satisfies ``author_tools.ports.StoriesPort``."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def page(self, *, after: str | None, since: datetime | None, kept: bool, limit: int) -> StoriesPage:
        params: dict[str, str | int] = {"limit": limit, "kept": "true" if kept else "false"}
        if after is not None:
            params["after"] = after
        if since is not None:
            params["since"] = since.isoformat()
        answer = await _send(self._http, "GET", "/v1/stories", params=params)
        if answer.status_code == 400:
            raise ValueError("Consumer API refused the cursor or the time")
        if answer.status_code != 200:
            raise _unexpected(answer)
        return StoriesPage.model_validate_json(answer.content)

    async def story(self, story_id: StoryId) -> ReportedStory | None:
        answer = await _send(self._http, "GET", f"/v1/stories/{story_id}")
        if answer.status_code == 404:
            return None
        if answer.status_code != 200:
            raise _unexpected(answer)
        return ReportedStory.model_validate_json(answer.content)


class HttpDesk:
    """Satisfies ``author_tools.ports.DeskPort``."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def profile(self) -> Profile | None:
        answer = await _send(self._http, "GET", "/v1/profile")
        if answer.status_code == 404:
            return None
        if answer.status_code != 200:
            raise _unexpected(answer)
        return Profile.model_validate_json(answer.content)

    async def write(self, draft: ProfileDraft, *, dry_run: bool) -> ProfileWritten | Conflict:
        answer = await _send(
            self._http,
            "PUT",
            "/v1/profile",
            params={"dry-run": "true" if dry_run else "false"},
            json=draft.model_dump(mode="json", by_alias=True),
        )
        if answer.status_code == 409:
            current = answer.json().get("detail", {}).get("current")
            return Conflict(current if isinstance(current, int) else None)
        if answer.status_code != 200:
            raise _unexpected(answer)
        return ProfileWritten.model_validate_json(answer.content)

    async def record(self, feedback: Feedback) -> None:
        answer = await _send(self._http, "POST", "/v1/feedback", json=feedback.model_dump(mode="json", by_alias=True))
        if answer.status_code != 204:
            raise _unexpected(answer)

    async def feedback(self, since: datetime) -> tuple[Feedback, ...]:
        answer = await _send(self._http, "GET", "/v1/feedback", params={"since": since.isoformat()})
        if answer.status_code != 200:
            raise _unexpected(answer)
        return _FEEDBACK.validate_json(answer.content)
