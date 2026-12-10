"""The Fetcher's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from fetcher.adapters.http_client import GuardedPageClient, SystemResolver
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.adapters.routes import install
from fetcher.app.fetch import FetchUseCase
from fetcher.domain.guard import FetchLimits
from observability.http import router as observability_router


class FetcherSettings(BaseSettings):
    """Environment contract. No credential of any kind is accepted here."""

    model_config = SettingsConfigDict(env_prefix="FETCHER_", frozen=True)

    user_agent: str
    """Identifies the install to the sites it reads (a contact URL is customary)."""
    max_bytes: PositiveInt = 5 * 1024 * 1024
    timeout_seconds: PositiveFloat = 30.0
    max_redirects: PositiveInt = 5
    refused_cidrs: tuple[str, ...] = ()
    """Extra ranges the guard refuses (an install's cluster and service ranges)."""


def create_app(settings: FetcherSettings) -> FastAPI:
    """``POST /v1/fetch``, ``/metrics``, ``/healthz``; no event route."""
    client = GuardedPageClient(
        resolver=SystemResolver(),
        limits=FetchLimits(
            max_bytes=settings.max_bytes,
            timeout_seconds=settings.timeout_seconds,
            max_redirects=settings.max_redirects,
        ),
        user_agent=settings.user_agent,
        refused_cidrs=settings.refused_cidrs,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()

    app = FastAPI(title="Fetcher", lifespan=lifespan)
    install(
        app,
        FetchUseCase(
            client=client,
            feeds=FeedparserFeeds(),
            listings={"github-trending": GitHubTrendingListing()},
            articles=TrafilaturaArticles(),
            readmes=GitHubReadme(),
        ),
    )
    app.include_router(observability_router)
    return app
