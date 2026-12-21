"""Author tools' composition root: an MCP server at ``/mcp`` (streamable HTTP, stateless), its callers holding a bearer
token, and ``/metrics``, ``/healthz``. It keeps no state: every call goes to Consumer API or the Interest desk."""

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from typing import Annotated, Any, Final

from fastapi import FastAPI
from pydantic import AfterValidator, AnyHttpUrl, PositiveFloat, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from author_tools.adapters.clients import HttpDesk, HttpStories, client
from author_tools.adapters.server import server
from author_tools.app.tools import AuthorTools
from observability.http import router as observability_router

type Scope = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
type Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
type Asgi = Callable[[Scope, Receive, Send], Awaitable[None]]

MCP_PATH: Final = "/mcp"


def _not_empty(token: SecretStr) -> SecretStr:
    if not token.get_secret_value().strip():
        raise ValueError("the token is empty")
    return token


Token = Annotated[SecretStr, AfterValidator(_not_empty)]


class AuthorToolsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTHOR_TOOLS_", frozen=True, env_ignore_empty=True)

    token: Token
    """The bearer token its callers present (an install's MCP gateway)."""
    stories_url: AnyHttpUrl
    """Consumer API's base URL."""
    stories_user: str
    stories_password: SecretStr
    """A login of scope ``deliver``."""
    desk_url: AnyHttpUrl
    """The Interest desk's base URL."""
    desk_user: str
    desk_password: SecretStr
    """A login of scope ``author``."""
    timeout_seconds: PositiveFloat = 20.0


def bearer_only(app: Asgi, token: SecretStr, path: str) -> Asgi:
    """``app``, with every HTTP request under ``path`` refused 401 unless it carries ``Bearer <token>``
    (constant-time)."""
    expected = f"Bearer {token.get_secret_value()}".encode()

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and str(scope["path"]).startswith(path):
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, expected):
                await send({"type": "http.response.start", "status": 401, "headers": [(b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await app(scope, receive, send)

    return guarded


def create_app(settings: AuthorToolsSettings) -> FastAPI:
    stories = client(
        str(settings.stories_url),
        settings.stories_user,
        settings.stories_password,
        timeout_seconds=settings.timeout_seconds,
    )
    desk = client(
        str(settings.desk_url), settings.desk_user, settings.desk_password, timeout_seconds=settings.timeout_seconds
    )
    mcp = server(AuthorTools(HttpStories(stories), HttpDesk(desk)))
    # Any host: the bearer token, not the Host header, decides who is served.
    tools = mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",  # noqa: S104
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            try:
                yield
            finally:
                await stories.aclose()
                await desk.aclose()

    app = FastAPI(title="Author tools", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.include_router(observability_router)
    app.mount("/", bearer_only(tools, settings.token, MCP_PATH))
    return app
