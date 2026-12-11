"""Story desk's composition root."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final, Literal, Self

from fastapi import FastAPI
from pydantic import AnyHttpUrl, PositiveFloat, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ItemEvidence, ItemSeen
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from models.openai_compatible import LangfuseTracing, OpenAICompatibleModels
from models.port import PromptRef
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from persistence.ports import Actor, CommandCause, UnitOfWork
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.system_clock import SystemClock
from story_desk.adapters.metrics import StoryDeskMetrics
from story_desk.adapters.pair_file import load_pairs
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import SHARED
from story_desk.app.evaluation import Measured, measure, report
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler
from story_desk.app.judges import Judges
from story_desk.app.placers import JudgedPlacer
from story_desk.ports import StoryDeskScope

_PROMPTS: Final = Path(__file__).parent / "prompts"


class JudgementSettings(BaseSettings):
    """What the judgement needs: all that ``evaluate-placement`` reads."""

    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True, env_ignore_empty=True)

    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    judge_model: str
    embed_model: str
    model_timeout_seconds: PositiveFloat = 30.0
    nearest_k: PositiveInt = 5
    """How many stories the judge is offered at most, beside the one that holds the item."""
    max_distance: PositiveFloat = 0.35
    """Cosine distance: a story farther away than this is not offered."""
    tracing: Literal["off", "langfuse"] = "off"
    """``langfuse``: every call goes there whole, the sources' texts included."""
    langfuse_host: AnyHttpUrl | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    @model_validator(mode="after")
    def _tracing_has_all_it_needs(self) -> Self:
        if self.tracing == "langfuse":
            wanted = ("langfuse_host", "langfuse_public_key", "langfuse_secret_key")
            if missing := [f"STORY_DESK_{name.upper()}" for name in wanted if getattr(self, name) is None]:
                raise ValueError(f"STORY_DESK_TRACING=langfuse needs {', '.join(missing)}")
        return self

    def models(self) -> OpenAICompatibleModels:
        tracing = None
        if self.tracing == "langfuse" and self.langfuse_host and self.langfuse_public_key and self.langfuse_secret_key:
            tracing = LangfuseTracing(
                host=str(self.langfuse_host).rstrip("/"),
                public_key=self.langfuse_public_key,
                secret_key=self.langfuse_secret_key,
            )
        return OpenAICompatibleModels(
            base_url=str(self.model_base_url),
            api_key=self.model_api_key,
            judge_model=self.judge_model,
            embed_model=self.embed_model,
            timeout_seconds=self.model_timeout_seconds,
            tracing=tracing,
        )


class StoryDeskSettings(JudgementSettings):
    database_url: SecretStr
    hop_token: HopToken
    waiting_max_attempts: PositiveInt = 5


class OtherEmbeddingModel(Exception):
    """The held vectors are from another model than the configured one, and vectors of two cannot be compared."""


def _prompt(file: str) -> PromptRef:
    """``<name>.v<version>.md``; read at the start, so a missing one stops it."""
    name, _, version = file.removesuffix(".md").rpartition(".v")
    return PromptRef(name=name, version=version, text=(_PROMPTS / file).read_text(encoding="utf-8"))


def _prompts() -> tuple[PromptRef, PromptRef]:
    """The same-story judge's and the headline judge's."""
    return _prompt("same-story.v1.md"), _prompt("headline.v1.md")


async def _check_embedding_model(units: UnitOfWork[StoryDeskScope], configured: str) -> None:
    held = await units.run(Actor("story-desk", CommandCause("start")), lambda scope: scope.index.embedding_models())
    if others := sorted(held - {configured}):
        raise OtherEmbeddingModel(
            f"STORY_DESK_EMBED_MODEL is {configured}, but the stories' vectors are from {', '.join(others)}. Set it "
            "back, or empty the table story_vectors: then no item joins a story placed before."
        )


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence``, ``/metrics``, ``/healthz``."""
    database = connect(settings.database_url)
    units = SqlUnitOfWork[StoryDeskScope](
        database,
        lambda session: SqlStoryDeskScope(
            session, waiting_max_attempts=settings.waiting_max_attempts, embed_model=settings.embed_model
        ),
    )
    models = settings.models()
    same_story, headline = _prompts()
    placer = JudgedPlacer(
        models=models,
        units=units,
        nearest_k=settings.nearest_k,
        max_distance=settings.max_distance,
        same_story_prompt=same_story,
        headline_prompt=headline,
    )
    clock = SystemClock()
    emitter = Emitter("story-desk", clock)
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
        try:
            await _check_embedding_model(units, settings.embed_model)
            yield
        finally:
            await models.aclose()
            await database.dispose()

    app = FastAPI(title="Story desk", docs_url=None, redoc_url=None, lifespan=lifespan)
    install(app, intake)
    app.include_router(observability_router)
    refresh_on_scrape(app, WaitingWorkMetrics(database, SHARED).refresh)
    refresh_on_scrape(app, StoryDeskMetrics(database).refresh)
    return app


def evaluate_placement(settings: JudgementSettings, pairs_file: Path) -> str:
    """Measure the judgement on the labelled pairs in ``pairs_file``, with the models and the limits of ``settings``."""
    pairs = load_pairs(pairs_file)
    same_story, headline = _prompts()

    async def run() -> tuple[Measured, ...]:
        models = settings.models()
        judges = Judges(models=models, same_story_prompt=same_story, headline_prompt=headline)
        try:
            return await measure(
                pairs,
                judges,
                nearest_k=settings.nearest_k,
                max_distance=settings.max_distance,
                now=SystemClock().now(),
            )
        finally:
            await models.aclose()

    return report(
        asyncio.run(run()),
        judge_model=settings.judge_model,
        embed_model=settings.embed_model,
        settings=f"nearest_k {settings.nearest_k}, max_distance {settings.max_distance}",
    )
