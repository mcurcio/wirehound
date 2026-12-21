"""Consumer API's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from pydantic import AnyHttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from consumer_api.adapters import routes
from consumer_api.adapters.atom import FeedgenAtom
from consumer_api.adapters.consumers import ConfiguredConsumers, load_consumers
from consumer_api.adapters.repositories import SqlConsumerApiScope
from consumer_api.app.feed import FeedQuery
from consumer_api.app.handlers import StoryChangedHandler, StoryGoneHandler, StoryJudgedHandler
from consumer_api.app.stories import StoriesQuery
from consumer_api.ports import ConsumerApiScope
from contracts.internal.events import StoryChanged, StoryGone, StoryJudged
from events.handler import Route
from events.intake import HopToken, Intake, install
from observability.http import router as observability_router
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.system_clock import SystemClock


class ConsumerApiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONSUMER_API_", frozen=True)

    database_url: SecretStr
    hop_token: HopToken
    consumers_file: Path
    """YAML list of ``ConsumerCredential`` (name, scope, password_sha256)."""
    feed_id: str
    feed_title: str = "News"
    public_url: AnyHttpUrl
    """The base URL readers use; the feed's self link is ``<public_url>/feed.atom``."""
    interest_feed_title: str = "News for you"
    """``/interest.atom``'s title; its id is ``<feed_id>#interest``."""


def create_app(settings: ConsumerApiSettings) -> FastAPI:
    """Intake routes ``StoryChanged``, ``StoryGone`` and ``StoryJudged``; ``GET /feed.atom``, ``GET /interest.atom``,
    ``GET /v1/stories``, ``/metrics``, ``/healthz``."""
    directory = ConfiguredConsumers(load_consumers(settings.consumers_file))
    database = connect(settings.database_url)
    units = SqlUnitOfWork[ConsumerApiScope](database, SqlConsumerApiScope)
    clock = SystemClock()
    public = str(settings.public_url).rstrip("/")
    renderer = FeedgenAtom(feed_id=settings.feed_id, title=settings.feed_title, self_url=f"{public}/feed.atom")
    interest = FeedgenAtom(
        feed_id=f"{settings.feed_id}#interest",
        title=settings.interest_feed_title,
        self_url=f"{public}/interest.atom",
    )
    intake = Intake[ConsumerApiScope](
        service="consumer-api",
        token=settings.hop_token,
        routes=[
            Route(StoryChanged, StoryChangedHandler()),
            Route(StoryGone, StoryGoneHandler()),
            Route(StoryJudged, StoryJudgedHandler()),
        ],
        unit_of_work=units,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await database.dispose()

    app = FastAPI(title="Consumer API", docs_url=None, redoc_url=None, lifespan=lifespan)
    install(app, intake)
    routes.install(
        app,
        query=FeedQuery(units, renderer),
        interest=FeedQuery(units, interest, kept_only=True),
        stories=StoriesQuery(units),
        directory=directory,
        clock=clock,
    )
    app.include_router(observability_router)
    return app
