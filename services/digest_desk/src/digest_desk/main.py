"""Digest desk's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final, Self

from fastapi import FastAPI
from pydantic import AnyHttpUrl, PositiveFloat, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ArticleRendered, Tick
from digest_desk.adapters.metrics import DigestDeskMetrics
from digest_desk.adapters.repositories import SqlDigestDeskScope
from digest_desk.adapters.tables import SHARED
from digest_desk.app.allowance import DailyAllowance
from digest_desk.app.digesting import MAX_MADE_BY, Digesting, Roles
from digest_desk.app.handlers import ArticleRenderedHandler, TickHandler
from digest_desk.ports import DigestDeskScope
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from models.openai_compatible import OpenAICompatibleModels
from models.port import PromptRef
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from observability.tracing import TracingSettings
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.errors import UnusableFile
from primitives.system_clock import SystemClock

_HERE: Final = Path(__file__).parent


class DigestDeskSettings(BaseSettings):
    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="DIGEST_DESK_", frozen=True, env_ignore_empty=True)

    database_url: SecretStr
    hop_token: HopToken
    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    digest_model: str
    """States each chunk's facts, with no tools. A pinned model, not an alias that moves: it is named in each digest."""
    verify_model: str
    """Checks each fact against its passages: a model of another family than ``digest_model``, pinned too."""
    model_timeout_seconds: PositiveFloat = 25.0
    daily_state_calls: PositiveInt = 200
    """Digest-model calls (one per chunk stated) a UTC day allows; once spent, chunks wait for the next day, the newest
    read article first. Verify-model calls are not counted."""

    @model_validator(mode="after")
    def _names_fit(self) -> Self:
        if len(f"digest={self.digest_model};verify={self.verify_model}") > MAX_MADE_BY:
            raise ValueError(f"the two model names take more than {MAX_MADE_BY} characters together")
        return self


def _prompt(name: str, version: str) -> PromptRef:
    path = _HERE / "prompts" / f"{name}.v{version}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise UnusableFile(f"{path}: cannot be read: {error}") from None
    return PromptRef(name=name, version=version, text=text)


def create_app(settings: DigestDeskSettings) -> FastAPI:
    """Intake routes ``ArticleRendered`` and ``Tick``; ``/metrics``, ``/healthz``. A prompt that cannot be read stops
    the start."""
    tracing = TracingSettings()
    database = connect(settings.database_url)
    units = SqlUnitOfWork[DigestDeskScope](database, SqlDigestDeskScope)

    def models(model: str) -> OpenAICompatibleModels:
        return OpenAICompatibleModels(
            base_url=str(settings.model_base_url),
            api_key=settings.model_api_key,
            judge_model=model,
            embed_model=None,
            timeout_seconds=settings.model_timeout_seconds,
            tracing=tracing.project(),
        )

    digest, verify = models(settings.digest_model), models(settings.verify_model)
    clock = SystemClock()
    digesting = Digesting(
        Roles(
            digest=digest,
            digest_model=settings.digest_model,
            digest_prompt=_prompt("digest", "1"),
            verify=verify,
            verify_model=settings.verify_model,
            verify_prompt=_prompt("verify", "1"),
        ),
        clock,
    )
    emitter = Emitter("digest-desk", clock)
    allowance = DailyAllowance(units, clock, settings.daily_state_calls)
    intake = Intake[DigestDeskScope](
        service="digest-desk",
        token=settings.hop_token,
        routes=[
            Route(ArticleRendered, ArticleRenderedHandler(digesting, allowance, units, emitter)),
            Route(Tick, TickHandler(digesting, allowance, units, emitter)),
        ],
        unit_of_work=units,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await digest.aclose()
            await verify.aclose()
            await database.dispose()

    app = FastAPI(title="Digest desk", docs_url=None, redoc_url=None, lifespan=lifespan)
    install(app, intake)
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    refresh_on_scrape(app, DigestDeskMetrics(database).refresh)
    return app
