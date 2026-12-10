"""Story desk's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ItemEvidence, ItemSeen
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake, install
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.system_clock import SystemClock
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import SHARED
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler
from story_desk.app.placers import LinkPlacer
from story_desk.ports import StoryDeskScope


class StoryDeskSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True)

    database_url: SecretStr
    hop_token: SecretStr
    waiting_max_attempts: PositiveInt = 5
    # S2 adds, all required: model_base_url, model_api_key, judge_model, embed_model, nearest_k, max_distance.


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence`` (and ``ReplayRequested``, S4), ``/metrics``, ``/healthz``."""
    database = connect(settings.database_url)
    units = SqlUnitOfWork[StoryDeskScope](
        database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=settings.waiting_max_attempts)
    )
    clock = SystemClock()
    placer, emitter = LinkPlacer(), Emitter("story-desk", clock)
    intake = Intake[StoryDeskScope](
        service="story-desk",
        token=settings.hop_token,
        routes=[
            Route(ItemSeen, ItemSeenHandler(placer, units, emitter, clock)),
            Route(ItemEvidence, ItemEvidenceHandler(placer, units, emitter, clock)),
        ],
        unit_of_work=units,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await database.dispose()

    app = FastAPI(title="Story desk", docs_url=None, redoc_url=None, lifespan=lifespan)
    install(app, intake)
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    return app
