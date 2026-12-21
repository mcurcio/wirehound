"""Interest desk's composition root."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

from fastapi import FastAPI
from pydantic import AnyHttpUrl, PositiveFloat, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import StoryChanged, StoryGone, Tick
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from interest_desk.adapters import routes
from interest_desk.adapters.repositories import SqlInterestDeskScope
from interest_desk.adapters.tables import SHARED
from interest_desk.app.author import Author
from interest_desk.app.handlers import StoryChangedHandler, StoryGoneHandler, TickHandler
from interest_desk.app.judging import Judging
from interest_desk.ports import InterestDeskScope
from logins import ConfiguredLogins, load_logins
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


class InterestDeskSettings(BaseSettings):
    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="INTEREST_DESK_", frozen=True, env_ignore_empty=True)

    database_url: SecretStr
    hop_token: HopToken
    consumers_file: Path
    """YAML list of logins (name, scope ``author``, password_sha256), in Consumer API's form."""
    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    judge_model: str
    """Asked once for a borderline story, with no tools."""
    embed_model: str
    model_timeout_seconds: PositiveFloat = 30.0


def _borderline_prompt() -> PromptRef:
    path = _HERE / "prompts" / "borderline.v1.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise UnusableFile(f"{path}: cannot be read: {error}") from None
    return PromptRef(name="borderline", version="1", text=text)


def create_app(settings: InterestDeskSettings) -> FastAPI:
    """Intake routes ``StoryChanged``, ``StoryGone`` and ``Tick``; the author's ``/v1/profile`` and ``/v1/feedback``;
    ``/metrics``, ``/healthz``. A logins file or prompt that cannot be used stops the start."""
    logins = ConfiguredLogins(load_logins(settings.consumers_file, scopes={routes.AUTHOR}))
    prompt = _borderline_prompt()
    tracing = TracingSettings()
    database = connect(settings.database_url)
    units = SqlUnitOfWork[InterestDeskScope](database, SqlInterestDeskScope)
    models = OpenAICompatibleModels(
        base_url=str(settings.model_base_url),
        api_key=settings.model_api_key,
        judge_model=settings.judge_model,
        embed_model=settings.embed_model,
        timeout_seconds=settings.model_timeout_seconds,
        tracing=tracing.project(),
    )
    clock = SystemClock()
    judging = Judging(models=models, prompt=prompt)
    emitter = Emitter("interest-desk", clock)
    intake = Intake[InterestDeskScope](
        service="interest-desk",
        token=settings.hop_token,
        routes=[
            Route(StoryChanged, StoryChangedHandler(judging, units, emitter, clock)),
            Route(StoryGone, StoryGoneHandler(emitter, clock)),
            Route(Tick, TickHandler(judging, units, emitter, clock)),
        ],
        unit_of_work=units,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await models.aclose()
            await database.dispose()

    app = FastAPI(title="Interest desk", docs_url=None, redoc_url=None, lifespan=lifespan)
    install(app, intake)
    routes.install(app, author=Author(units), logins=logins)
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    return app
