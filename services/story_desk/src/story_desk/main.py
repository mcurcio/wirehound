"""Story desk's composition root, and the store eval's (``store-eval``): both build the one placing core
(``app.placing.Placing``) from the same settings."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from random import Random
from typing import Final, Self, final

from fastapi import FastAPI
from pydantic import AnyHttpUrl, Field, PositiveFloat, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ItemEvidence, ItemSeen
from evals import picks
from evals.eval_sets import EvalSets, RecordedCall
from evals.settings import JudgeEndpointSettings, LangfuseSettings
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from models.openai_compatible import OpenAICompatibleModels
from models.port import ModelPort, PromptRef, ReplayPort, TraceNotes
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from observability.tracing import TracingSettings
from persistence.ports import Actor, CommandCause, UnitOfWork
from persistence.sqlalchemy.database import Database, connect
from persistence.sqlalchemy.metrics import WaitingWorkMetrics
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from primitives.clock import Clock
from primitives.errors import UnusableFile
from primitives.result import Err, Ok, Result
from primitives.system_clock import SystemClock
from sameness import files
from sameness.bundle import BundleRefusal, parse_bundle, read_bundle
from sameness.judge import SamenessJudge
from sameness.version import JudgeVersion, VersionFingerprint
from story_desk.adapters.eval_sets import HEADLINE, PLACE, headline_set, place_set, recorded_items, seed_items
from story_desk.adapters.finder import FinderSettings
from story_desk.adapters.metrics import StoryDeskMetrics
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import SHARED
from story_desk.adapters.vectors import CachedReadingVectors
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler
from story_desk.app.placing import Placing
from story_desk.app.store_eval import CountedModels, StoreNotEmpty, measure
from story_desk.app.store_report import report
from story_desk.app.versions import take_up
from story_desk.app.words import WordsJudge
from story_desk.ports import StoryDeskScope

_HERE: Final = Path(__file__).parent
_MIGRATIONS: Final = _HERE / "migrations"


class JudgementSettings(BaseSettings):
    """What placing needs besides a database: all that ``store-eval`` reads beside its scratch store."""

    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True, env_ignore_empty=True)

    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    judge_model: str
    embed_model: str
    model_timeout_seconds: PositiveFloat = 30.0
    candidate_limit: PositiveInt = 5
    """At most this many stories by meaning, and as many more sharing a subject (``FinderSettings.limit``)."""
    max_distance: PositiveFloat = 0.35
    """Cosine distance: a story farther away than this is not offered by meaning."""
    example_limit: int = Field(default=4, ge=0)
    """At most this many graded pairs shown to the judge, the nearest first."""
    judge_bundle: Path | None = None
    """The directory of the judge version's bundle; with it, ``judge_version`` names that version."""
    judge_version: VersionFingerprint | None = None
    """The fingerprint the install names: a bundle of another one stops the start."""

    @model_validator(mode="after")
    def _bundle_named(self) -> Self:
        """Both of ``judge_bundle`` and ``judge_version``, or neither (the shipped default); ``ValueError``
        ``STORY_DESK_JUDGE_BUNDLE and STORY_DESK_JUDGE_VERSION go together`` otherwise."""
        if (self.judge_bundle is None) != (self.judge_version is None):
            raise ValueError("STORY_DESK_JUDGE_BUNDLE and STORY_DESK_JUDGE_VERSION go together")
        return self

    def models(self, tracing: TracingSettings) -> OpenAICompatibleModels:
        return OpenAICompatibleModels(
            base_url=str(self.model_base_url),
            api_key=self.model_api_key,
            judge_model=self.judge_model,
            embed_model=self.embed_model,
            timeout_seconds=self.model_timeout_seconds,
            tracing=tracing.project(),
        )

    def finder(self) -> FinderSettings:
        """The candidate finder's settings, for every scope this install opens."""
        return FinderSettings(embed_model=self.embed_model, limit=self.candidate_limit, max_distance=self.max_distance)

    def version(self) -> JudgeVersion:
        """The judge version in force: the bundle in ``judge_bundle`` read with ``named=judge_version``, or the shipped
        default (``sameness.files.default_bundle`` named ``DEFAULT_VERSION``). Raises ``primitives.errors.UnusableFile``
        naming the directory and the ``BundleRefusal`` (kind, detail, and the computed fingerprint when there is one):
        the start stops."""
        if self.judge_bundle is None or self.judge_version is None:
            return _version(
                "the shipped default bundle", read_bundle(files.default_bundle(), named=files.DEFAULT_VERSION)
            )
        bundle = files.read_bundle_dir(self.judge_bundle)
        return _version(str(self.judge_bundle), read_bundle(bundle, named=self.judge_version))


def _version(where: str, read: Result[JudgeVersion, BundleRefusal]) -> JudgeVersion:
    """The version read, or ``UnusableFile`` naming where it was read and why it cannot be used."""
    match read:
        case Ok(value=version):
            return version
        case Err(error=refusal):
            computed = "" if refusal.computed is None else f" (its fingerprint is {refusal.computed})"
            raise UnusableFile(f"{where}: {refusal.kind}: {refusal.detail}{computed}")


class StoryDeskSettings(JudgementSettings):
    database_url: SecretStr
    hop_token: HopToken
    waiting_max_attempts: PositiveInt = 5


class StoreEvalSettings(JudgementSettings):
    """``store-eval``'s: Story desk's judgement settings and a scratch store of its own, never a desk's."""

    store_eval_database_url: SecretStr = Field(alias="STORE_EVAL_DATABASE_URL")
    """Its own name, not Story desk's: no setting meant for a desk can point the store eval at that desk's records."""


class OtherEmbeddingModel(Exception):
    """The held vectors are from another model than the configured one, and vectors of two cannot be compared."""


async def check_embedding_model(units: UnitOfWork[StoryDeskScope], configured: str) -> None:
    """Raises :class:`OtherEmbeddingModel` naming both models and the way out (set it back, or empty
    ``story_vectors``: then no item joins a story placed before)."""
    held = await units.run(_START, lambda scope: scope.finder.embedding_models())
    if others := sorted(held - {configured}):
        raise OtherEmbeddingModel(
            f"STORY_DESK_EMBED_MODEL is {configured}, but the stories' vectors are from {', '.join(others)}. Set it "
            "back, or empty the table story_vectors: then no item joins a story placed before."
        )


_START: Final = Actor("story-desk", CommandCause("start"))


def _headline_prompt() -> PromptRef:
    """Story desk's own question (the words a reader gets); read at the start, so a missing file stops it."""
    path = _HERE / "prompts" / "headline.v2.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise UnusableFile(f"{path}: cannot be read: {error}") from None
    return PromptRef(name="headline", version="2", text=text)


def _units(
    database: Database, settings: JudgementSettings, waiting_max_attempts: int
) -> SqlUnitOfWork[SqlStoryDeskScope]:
    finder = settings.finder()
    return SqlUnitOfWork[SqlStoryDeskScope](
        database,
        lambda session: SqlStoryDeskScope(session, waiting_max_attempts=waiting_max_attempts, finder=finder),
    )


def _placing(
    settings: JudgementSettings,
    version: JudgeVersion,
    *,
    models: ModelPort,
    units: SqlUnitOfWork[SqlStoryDeskScope],
    clock: Clock,
    notes: TraceNotes | None = None,
) -> Placing:
    """The one placing core, as the service and the store eval both build it. ``notes``: where the headline rules are
    scored (the service's traced models); the store eval scores nothing."""
    return Placing(
        judge=SamenessJudge(models=models, mechanics=files.mechanics(), judge_model=settings.judge_model),
        words=WordsJudge(models=models, prompt=_headline_prompt(), notes=notes),
        vectors=CachedReadingVectors(models=models, units=units, embed_model=settings.embed_model),
        version=version,
        units=units,
        clock=clock,
        example_limit=settings.example_limit,
    )


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence``, ``/metrics``, ``/healthz``. Before the app is built:
    ``settings.version()`` and ``sameness.files.mechanics()`` (an ``UnusableFile`` stops the start). In its lifespan:
    the embedding-model check, then ``app.versions.take_up``; at shutdown the models are closed and the traces sent."""
    version = settings.version()
    tracing = TracingSettings()
    database = connect(settings.database_url)
    units = _units(database, settings, settings.waiting_max_attempts)
    models = settings.models(tracing)
    clock = SystemClock()
    placing = _placing(settings, version, models=models, units=units, clock=clock, notes=models)
    emitter = Emitter("story-desk", clock)
    intake = Intake[StoryDeskScope](
        service="story-desk",
        token=settings.hop_token,
        routes=[
            Route(ItemSeen, ItemSeenHandler(placing, units, emitter, clock)),
            Route(ItemEvidence, ItemEvidenceHandler(placing, units, emitter, clock)),
        ],
        unit_of_work=units,
        clock=clock,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            await check_embedding_model(units, settings.embed_model)
            await take_up(units, version)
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


def store_eval(settings: StoreEvalSettings) -> str:
    """Migrate the scratch store, run every shipped seed case through ``app.store_eval.measure`` and answer
    ``app.store_report.report``. Raises ``app.store_eval.StoreNotEmpty``, ``primitives.errors.UnusableFile`` and
    ``primitives.errors.Unavailable`` for the launcher to tell in one line."""
    cases, version = files.seed_cases(), settings.version()
    upgrade_to_head(settings.store_eval_database_url, _MIGRATIONS)
    finder = settings.finder()

    async def run() -> str:
        database = connect(settings.store_eval_database_url)
        models = settings.models(TracingSettings())
        counted, clock = CountedModels(models), SystemClock()
        units = _units(database, settings, waiting_max_attempts=1)
        try:
            # Before anything is written: the version is taken up only on a scratch store.
            if not await units.run(_START, lambda scope: scope.placements.is_empty()):
                raise StoreNotEmpty("the store holds placements: the store eval runs on an empty scratch store only")
            await take_up(units, version)
            placing = _placing(settings, version, models=counted, units=units, clock=clock)
            measured = await measure(cases, placing=placing, units=units, counted=counted, clock=clock)
        finally:
            await models.aclose()
            await database.dispose()
        return report(
            measured,
            judge_model=settings.judge_model,
            embed_model=settings.embed_model,
            finder=finder.fingerprint,
            version=version.fingerprint,
        )

    return asyncio.run(run())


def bundle_fingerprint(directory: Path) -> str:
    """The fingerprint of the bundle in ``directory`` (``sameness.bundle.parse_bundle``), for an operator to name in
    ``STORY_DESK_JUDGE_VERSION``. Raises ``primitives.errors.UnusableFile`` naming the directory and the refusal."""
    return _version(str(directory), parse_bundle(files.read_bundle_dir(directory))).fingerprint


# --- story-eval: the eval sets of Story desk's calls, run on candidate models ---------------------------------------

EVAL_ENVIRONMENT: Final = "eval"
"""The Langfuse environment of the candidates' traced calls: never the live one, whose judge rules would grade them."""


@final
@dataclass(frozen=True, slots=True)
class StoryEvalPlan:
    """What ``story-eval`` runs: ``models`` the cheapest first, the judges' model, the window the desk's own calls are
    sampled from (when a set is made), how many of each, the sample's seed, the desk's time limit for a call (graded as
    ``in_time``), how long a call may take before it counts as unanswered, and how many calls run at once."""

    models: tuple[str, ...]
    judge_model: str
    since: datetime
    until: datetime
    recorded_places: int
    seed_places_per_label: int
    headlines: int
    seed: int
    time_limit: float
    call_timeout: float
    concurrency: int


def story_eval(plan: StoryEvalPlan, *, project: LangfuseSettings, endpoint: JudgeEndpointSettings) -> str:
    """Make Story desk's eval sets in Langfuse when they do not exist yet (``app.eval_sets``), run every model of
    ``plan`` on each as an experiment, and answer each set's table (``evals.picks.report``) with the experiments'
    links. Every call goes through ``endpoint``: the candidates' and the judges'.

    Raises ``ValueError`` when the live environment is :data:`EVAL_ENVIRONMENT`, and
    ``evals.eval_sets.IncompleteRunError``."""
    if project.tracing_environment == EVAL_ENVIRONMENT:
        raise ValueError(f"the live traces' environment cannot be {EVAL_ENVIRONMENT!r}: the eval's calls go there")
    import langfuse.openai  # noqa: F401 - the import makes each candidate's and judge's call traced
    from langfuse import Langfuse

    client = Langfuse(
        base_url=str(project.host).rstrip("/"),
        public_key=project.public_key,
        secret_key=project.secret_key.get_secret_value(),
        environment=EVAL_ENVIRONMENT,
    )
    sets = EvalSets(client)
    place_prompt, headline_prompt = files.mechanics().place, _headline_prompt()
    version = _version("the shipped default bundle", read_bundle(files.default_bundle(), named=files.DEFAULT_VERSION))
    rng = Random(plan.seed)  # noqa: S311 - a sample, not a secret

    def recorded(observation: str) -> list[RecordedCall]:
        return list(
            sets.recorded(observation, environment=project.tracing_environment, since=plan.since, until=plan.until)
        )

    place, headline = place_set(place_prompt), headline_set(headline_prompt)
    stocked = {
        place.name: lambda: [
            *recorded_items(recorded(PLACE), plan.recorded_places, rng, prefer_candidates=True),
            *seed_items(files.seed_cases(), plan.seed_places_per_label, place_prompt, version),
        ],
        headline.name: lambda: recorded_items(recorded(HEADLINE), plan.headlines, rng, prefer_candidates=False),
    }

    def opened(model: str) -> Callable[[], AbstractAsyncContextManager[ReplayPort]]:
        @asynccontextmanager
        async def models() -> AsyncIterator[ReplayPort]:
            adapter = OpenAICompatibleModels(
                base_url=str(endpoint.llm_base_url),
                api_key=endpoint.llm_api_key,
                judge_model=model,
                embed_model=None,
                timeout_seconds=plan.call_timeout,
                tracing=None,
            )
            try:
                yield adapter
            finally:
                await adapter.aclose()

        return models

    told: list[str] = []
    started = SystemClock().now()
    try:
        for spec in (place, headline):
            items = sets.items(spec) or sets.make(spec, stocked[spec.name]())
            runs = [
                sets.run(
                    spec,
                    items,
                    model=model,
                    candidate=opened(model),
                    judges=opened(plan.judge_model),
                    run_name=f"{model} {started:%Y-%m-%d %H:%M}",
                    time_limit=plan.time_limit,
                    concurrency=plan.concurrency,
                )
                for model in plan.models
            ]
            sources = Counter(str(item.metadata.get("source")) for item in items)
            title = (
                f'set "{spec.name}": {len(items)} items ({", ".join(f"{n} {s}" for s, n in sorted(sources.items()))})'
            )
            told.append(picks.report(title, plan.models, [run.outcome for run in runs], spec.bars))
            told += [f"  {run.outcome.model}: {run.url}" for run in runs if run.url]
    finally:
        client.shutdown()
    return "\n\n".join(told)
