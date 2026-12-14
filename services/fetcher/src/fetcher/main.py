"""The Fetcher's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

from fetcher.adapters.http_client import HttpPageClient
from fetcher.adapters.isolation import SeparateProcess
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.adapters.routes import install
from fetcher.app.fetch import FetchUseCase
from fetcher.domain.limits import FetchLimits
from observability.http import router as observability_router


class FetcherSettings(BaseSettings):
    """Environment contract. No credential of any kind is accepted here."""

    model_config = SettingsConfigDict(env_prefix="FETCHER_", frozen=True)

    user_agent: str
    """Identifies the install to the sites it reads (a contact URL is customary)."""
    max_bytes: PositiveInt = 5 * 1024 * 1024
    timeout_seconds: PositiveFloat = 30.0
    max_redirects: PositiveInt = 5
    parse_memory_bytes: PositiveInt = 320 * 1024 * 1024
    """What reading one page may take. The container's own limit has to hold this times ``pages_at_once``, ``max_bytes``
    times ``fetches_at_once``, and some 200 MiB for the app and the process its readers are forked from: 880 MiB as it
    comes, where the example gives 1 GiB. Measured in the image, on arm64, with every place taken and both readers
    filling their memory: 755 MiB."""
    pages_at_once: PositiveInt = 2
    """How many pages are read at a time; the others wait."""
    fetches_at_once: PositiveInt = 8
    """How many requests may be in hand, each holding a page of up to ``max_bytes`` until it is read; one more is
    answered 503 and comes again. Sourcing's hop can send more (up to 8 for each partition of its topic), so a burst of
    news meets this bound on an ordinary day, and is fetched this many at a time."""


def create_app(settings: FetcherSettings) -> FastAPI:
    """``POST /v1/fetch``, ``/metrics``, ``/healthz``; no event route."""
    limits = FetchLimits(
        max_bytes=settings.max_bytes,
        timeout_seconds=settings.timeout_seconds,
        max_redirects=settings.max_redirects,
        parse_memory_bytes=settings.parse_memory_bytes,
    )
    client = HttpPageClient(limits=limits, user_agent=settings.user_agent)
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
            at_once=settings.fetches_at_once,
        ),
    )
    app.include_router(observability_router)
    return app
