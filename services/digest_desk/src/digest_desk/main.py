"""Digest desk's composition root."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from random import Random
from typing import Final, Self, final

from fastapi import FastAPI
from pydantic import AnyHttpUrl, Field, PositiveFloat, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ArticleRendered, Tick
from digest_desk.adapters.eval_files import JsonResults, trap_cases
from digest_desk.adapters.repositories import SqlDigestDeskScope
from digest_desk.adapters.tables import SHARED
from digest_desk.app.digesting import MAX_MADE_BY, Digesting, Roles
from digest_desk.app.eval_cases import sampled
from digest_desk.app.eval_scores import ModelScore, cheapest, table
from digest_desk.app.handlers import ArticleRenderedHandler, TickHandler
from digest_desk.app.model_eval import EvalRoles, Judge, ModelEval, Results, judge_prompt
from digest_desk.ports import DigestDeskScope
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from models.openai_compatible import OpenAICompatibleModels
from models.port import PromptRef
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from observability.tracing import LangfuseProject, TracingSettings
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.errors import UnusableFile
from primitives.system_clock import SystemClock

_HERE: Final = Path(__file__).parent


class ModelSettings(BaseSettings):
    """The model endpoint and the verify model: all that ``digest-eval`` reads of the desk's settings."""

    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="DIGEST_DESK_", frozen=True, env_ignore_empty=True)

    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    verify_model: str
    """Checks each fact against its passages: a model of another family than ``digest_model``, pinned too."""
    model_timeout_seconds: PositiveFloat = 25.0

    def models(
        self, model: str, *, timeout_seconds: float, tracing: LangfuseProject | None, embed_model: str | None = None
    ) -> OpenAICompatibleModels:
        return OpenAICompatibleModels(
            base_url=str(self.model_base_url),
            api_key=self.model_api_key,
            judge_model=model,
            embed_model=embed_model,
            timeout_seconds=timeout_seconds,
            tracing=tracing,
        )


class DigestDeskSettings(ModelSettings):
    database_url: SecretStr
    hop_token: HopToken
    oldest_tick_seconds: PositiveFloat = 300.0
    """A tick older than this takes no step, so a pause is not followed by a burst of the ticks it held up."""
    digest_model: str
    """States each chunk's facts, with no tools. A pinned model, not an alias that moves: it is named in each digest."""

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

    digest, verify = (
        settings.models(model, timeout_seconds=settings.model_timeout_seconds, tracing=tracing.project())
        for model in (settings.digest_model, settings.verify_model)
    )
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
    intake = Intake[DigestDeskScope](
        service="digest-desk",
        token=settings.hop_token,
        routes=[
            Route(ArticleRendered, ArticleRenderedHandler(digesting.makers, emitter)),
            Route(
                Tick,
                TickHandler(
                    digesting, units, emitter, clock, oldest_tick=timedelta(seconds=settings.oldest_tick_seconds)
                ),
            ),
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
    return app


class DigestEvalSettings(ModelSettings):
    """``digest-eval``'s: the desk's model endpoint and verify model, and an embedding model for the consensus."""

    eval_embed_model: str = Field(alias="DIGEST_EVAL_EMBED_MODEL")
    """Its own name: the desk embeds nothing. Served by the same endpoint."""


@final
@dataclass(frozen=True, slots=True)
class EvalJudge:
    """The ``facts_grounded`` judge, called directly: its model, an OpenAI-compatible endpoint and its key, and its
    prompt as Langfuse holds it (with ``{{data}}`` and ``{{answer}}``)."""

    model: str
    base_url: str
    api_key: SecretStr
    template: str


def digest_eval(
    settings: DigestEvalSettings,
    *,
    models: Sequence[str],
    out: Path,
    verify_timeout: float,
    judge: EvalJudge | None,
    traced: Callable[[str], Iterable[Mapping[str, object]]] | None,
    size: int,
    seed: int,
) -> str:
    """Run ``app.model_eval`` for ``models`` (the most expensive first) and answer its report. The cases are those of
    ``out`` when it holds any; else the shipped trap cases and ``size`` of the data blocks ``traced`` reads of the
    calls named for the digest prompt, sampled with ``seed``, saved to ``out`` before any call.

    Nothing is traced: an eval call never reaches the install's Langfuse project, so no judge rule of the live
    environment grades it, and the results file holds every answer. A candidate's call has the desk's own time limit
    (``DIGEST_DESK_MODEL_TIMEOUT_SECONDS``), as it would in the desk; the verifier's and the judge's have
    ``verify_timeout``.

    Raises ``primitives.errors.UnusableFile``, ``primitives.errors.Unavailable`` and ``app.model_eval.CannotScore``
    for the launcher to tell in one line."""
    prompt = _prompt("digest", "1")
    store = JsonResults(out)
    results = store.load()
    reused = results is not None
    if results is None:
        blocks = traced(prompt.name) if traced is not None else ()
        results = Results(cases=(*trap_cases(), *sampled(blocks, size, Random(seed))))  # noqa: S311 - a sample
        store.save(results)

    async def run() -> tuple[ModelScore, ...]:
        candidates = {
            model: settings.models(model, timeout_seconds=settings.model_timeout_seconds, tracing=None)
            for model in models
        }
        # One client for the verifier and the embeddings: the same endpoint, both with the long time limit.
        verify = settings.models(
            settings.verify_model, timeout_seconds=verify_timeout, tracing=None, embed_model=settings.eval_embed_model
        )
        judging = None
        if judge is not None:
            port = OpenAICompatibleModels(
                base_url=judge.base_url,
                api_key=judge.api_key,
                judge_model=judge.model,
                embed_model=None,
                timeout_seconds=verify_timeout,
                tracing=None,
            )
            judging = Judge(judge.model, port, judge_prompt(judge.template))
        roles = EvalRoles(
            candidates=candidates,
            digest_prompt=prompt,
            verify=verify,
            verify_model=settings.verify_model,
            verify_prompt=_prompt("verify", "1"),
            embed=verify,
            embed_model=settings.eval_embed_model,
            judge=judging,
        )
        try:
            return await ModelEval(roles, results, store, SystemClock()).run()
        finally:
            for each in (*candidates.values(), verify, *(() if judging is None else (judging.port,))):
                await each.aclose()

    rows = asyncio.run(run())
    traced_count = sum(case.traced for case in results.cases)
    best = cheapest(rows)
    return "\n".join(
        [
            *([f"the cases of {out}: delete it for a new sample"] if reused else []),
            f"{len(results.cases)} cases ({len(results.cases) - traced_count} traps, {traced_count} traced), "
            f"verify {settings.verify_model}, embeddings {settings.eval_embed_model}, "
            f"judge {'none' if judge is None else judge.model}; answers in {out}",
            table(rows),
            f"cheapest passing: {best}" if best else "no model passes",
        ]
    )
