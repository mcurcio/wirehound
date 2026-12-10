"""Sourcing's composition root: settings from the environment, the app, nothing computed here."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI
from pydantic import AnyHttpUrl, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import FetchDue, ReadDue, Tick
from events.emitter import Emitter
from events.handler import Route
from events.intake import Intake, install
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.system_clock import SystemClock
from sourcing.adapters.fetcher_client import HttpFetcher
from sourcing.adapters.repositories import SqlSourcingScope
from sourcing.adapters.source_file import load_source_list
from sourcing.adapters.tables import SHARED
from sourcing.app.handlers import FetchDueHandler, ReadDueHandler, TickHandler
from sourcing.ports import SourcingScope


class SourcingSettings(BaseSettings):
    """Environment contract (documented in D1). Every value required unless defaulted; a missing one stops the start."""

    model_config = SettingsConfigDict(env_prefix="SOURCING_", frozen=True)

    database_url: SecretStr
    hop_token: SecretStr
    fetcher_url: AnyHttpUrl
    source_list: Path
    fetch_timeout_seconds: float = 45.0
    waiting_max_attempts: PositiveInt = 5


def create_app(settings: SourcingSettings) -> FastAPI:
    """Load and check the source list (a bad entry stops the start); wire the intake routes ``Tick``, ``ReadDue``,
    ``FetchDue`` (and ``ReplayRequested``, S4), ``/metrics`` and ``/healthz``."""
    sources = load_source_list(settings.source_list)
    clock = SystemClock()
    emitter = Emitter("sourcing", clock)
    database = connect(settings.database_url)
    fetcher = HttpFetcher.at(str(settings.fetcher_url), timeout_seconds=settings.fetch_timeout_seconds)
    units = SqlUnitOfWork[SourcingScope](
        database, partial(SqlSourcingScope, waiting_max_attempts=settings.waiting_max_attempts)
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await fetcher.aclose()
        await database.dispose()

    app = FastAPI(title="Sourcing", lifespan=lifespan)
    install(
        app,
        Intake[SourcingScope](
            service="sourcing",
            token=settings.hop_token,
            routes=[
                Route(Tick, TickHandler(sources, emitter)),
                Route(ReadDue, ReadDueHandler(sources, fetcher, units, emitter, clock)),
                Route(FetchDue, FetchDueHandler(fetcher, emitter, clock)),
            ],
            unit_of_work=units,
            clock=clock,
        ),
    )
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    return app
