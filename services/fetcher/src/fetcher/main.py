"""The Fetcher's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import PositiveFloat, PositiveInt, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from fetcher.adapters.http_client import GuardedPageClient, SystemResolver
from fetcher.adapters.isolation import SeparateProcess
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
    parse_memory_bytes: PositiveInt = 384 * 1024 * 1024
    """What reading one page may take. Keep this times ``pages_at_once``, and some 200 MB for the app, below the
    container's own limit."""
    pages_at_once: PositiveInt = 2
    """How many pages are read at a time; the others wait."""
    refused_cidrs: tuple[str, ...] = ()
    """Extra ranges the address guard refuses (an install's cluster and service ranges). Refused itself until S3 brings
    the guard: an install that sets it must not believe that it holds."""

    @field_validator("refused_cidrs")
    @classmethod
    def _not_enforced_yet(cls, ranges: tuple[str, ...]) -> tuple[str, ...]:
        if ranges:
            raise ValueError("not supported in this version, which refuses no address: unset it")
        return ranges


def create_app(settings: FetcherSettings) -> FastAPI:
    """``POST /v1/fetch``, ``/metrics``, ``/healthz``; no event route."""
    limits = FetchLimits(
        max_bytes=settings.max_bytes,
        timeout_seconds=settings.timeout_seconds,
        max_redirects=settings.max_redirects,
        parse_memory_bytes=settings.parse_memory_bytes,
    )
    client = GuardedPageClient(
        resolver=SystemResolver(),
        limits=limits,
        user_agent=settings.user_agent,
        refused_cidrs=settings.refused_cidrs,
    )

    isolation = SeparateProcess(limits=limits, at_once=settings.pages_at_once)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await isolation.start()
        yield
        await client.aclose()
        isolation.close()

    app = FastAPI(title="Fetcher", lifespan=lifespan)
    install(
        app,
        FetchUseCase(
            client=client,
            feeds=FeedparserFeeds(),
            listings={"github-trending": GitHubTrendingListing()},
            articles=TrafilaturaArticles(),
            readmes=GitHubReadme(),
            isolation=isolation,
        ),
    )
    app.include_router(observability_router)
    return app
