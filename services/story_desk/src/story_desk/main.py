"""Story desk's composition root, and the store eval's (``store-eval``): both build the one placing core
(``app.placing.Placing``) from the same settings."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from typing import Final, Self, final

from fastapi import FastAPI
from pydantic import AnyHttpUrl, Field, PositiveFloat, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from contracts.internal.events import ItemEvidence, ItemSeen, Tick
from evals import picks
from evals.eval_sets import EXPERIMENT_ENVIRONMENT, EvalSets
from evals.project import Project
from evals.sets import SetItem, SetSpec
from evals.settings import CandidateEndpointSettings, EndpointSettings, JudgeEndpointSettings, LangfuseSettings
from events.emitter import Emitter
from events.handler import Route
from events.intake import HopToken, Intake, install
from models.openai_compatible import OpenAICompatibleModels
from models.port import ModelPort, PromptRef, ReplayPort, TraceNotes
from observability.http import refresh_on_scrape
from observability.http import router as observability_router
from observability.tracing import LangfuseProject, TracingSettings, trace_openai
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
from story_desk.adapters.finder import FinderSettings
from story_desk.adapters.metrics import StoryDeskMetrics
from story_desk.adapters.placed import placed
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import SHARED
from story_desk.adapters.vectors import CachedReadingVectors
from story_desk.app.eval_sets import asked_with, headline_set, place_set, recorded_items, seed_items, stocked
from story_desk.app.handlers import ItemEvidenceHandler, ItemSeenHandler, TickHandler
from story_desk.app.placing import Placing
from story_desk.app.placing_report import report as placing_report_of
from story_desk.app.store_eval import CountedModels, StoreNotEmpty, measure
from story_desk.app.store_report import report
from story_desk.app.versions import take_up
from story_desk.app.words import WordsJudge
from story_desk.domain.pace import Pace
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
    placing_timeout_seconds: PositiveFloat = Field(default=50.0, lt=60)
    """What placing one item may take, its model calls together: less than the 60 s the hop waits for an answer."""
    candidate_limit: PositiveInt = 5
    """At most this many stories by meaning, and as many more sharing a subject (``FinderSettings.limit``)."""
    max_distance: PositiveFloat = 0.35
    """Cosine distance: a story farther away than this is not offered by meaning."""
    join_distance: PositiveFloat | None = None
    """Cosine distance: an item offered one story only, no farther away than this, joins it without the judge being
    asked. Not set: the judge is always asked. ``placing-report`` shows what each distance would have joined."""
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
        """``judge_version(judge_bundle, judge_version)``: the judge version in force."""
        return judge_version(self.judge_bundle, self.judge_version)


def judge_version(bundle: Path | None, named: VersionFingerprint | None) -> JudgeVersion:
    """The bundle in ``bundle`` read with ``named``, or the shipped default (``sameness.files.default_bundle`` named
    ``DEFAULT_VERSION``) without them. Raises ``primitives.errors.UnusableFile`` naming the directory and the
    ``BundleRefusal`` (kind, detail, and the computed fingerprint when there is one): the start stops."""
    if bundle is None or named is None:
        return _version("the shipped default bundle", read_bundle(files.default_bundle(), named=files.DEFAULT_VERSION))
    return _version(str(bundle), read_bundle(files.read_bundle_dir(bundle), named=named))


def _version(where: str, read: Result[JudgeVersion, BundleRefusal]) -> JudgeVersion:
    """The version read, or ``UnusableFile`` naming where it was read and why it cannot be used."""
    match read:
        case Ok(value=version):
            return version
        case Err(error=refusal):
            computed = "" if refusal.computed is None else f" (its fingerprint is {refusal.computed})"
            raise UnusableFile(f"{where}: {refusal.kind}: {refusal.detail}{computed}")


_TEN_YEARS: Final = 10 * 365 * 86400.0
"""In seconds: a longer age could reach back before the calendar starts."""


class StoryDeskSettings(JudgementSettings):
    database_url: SecretStr
    hop_token: HopToken
    waiting_max_attempts: PositiveInt = 5
    oldest_tick_seconds: PositiveFloat = 300.0
    """A tick older than this places nothing, so a pause is not followed by a burst of the ticks it held up."""
    old_after_seconds: float = Field(default=86400.0, gt=0, le=_TEN_YEARS)
    """An item first seen longer ago than this is old (``domain.pace``)."""
    old_every_minutes: PositiveInt = 1
    """Old items have a turn every this many minutes only; 1: whenever no news was left untried."""

    def pace(self) -> Pace:
        return Pace(old_after=timedelta(seconds=self.old_after_seconds), old_every=self.old_every_minutes)


class StoreEvalSettings(JudgementSettings):
    """``store-eval``'s: Story desk's judgement settings and a scratch store of its own, never a desk's."""

    store_eval_database_url: SecretStr = Field(alias="STORE_EVAL_DATABASE_URL")
    """Its own name, not Story desk's: no setting meant for a desk can point the store eval at that desk's records."""


class PlacingReportSettings(BaseSettings):
    """``placing-report``'s: Story desk's own database, read only, and the model its vectors are from."""

    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True, env_ignore_empty=True)

    database_url: SecretStr
    embed_model: str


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
        seconds=settings.placing_timeout_seconds,
        join_distance=settings.join_distance,
    )


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence`` and ``Tick``; ``/metrics``, ``/healthz``. Before the app is built:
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
            Route(ItemSeen, ItemSeenHandler(clock)),
            Route(ItemEvidence, ItemEvidenceHandler()),
            Route(
                Tick,
                TickHandler(
                    placing,
                    units,
                    emitter,
                    clock,
                    oldest_tick=timedelta(seconds=settings.oldest_tick_seconds),
                    pace=settings.pace(),
                ),
            ),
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
    refresh_on_scrape(app, StoryDeskMetrics(database, settings.pace().old_after).refresh)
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


def placing_report(settings: PlacingReportSettings) -> str:
    """``app.placing_report.report`` of the desk's whole placement log. Raises ``primitives.errors.Unavailable`` when
    the database cannot be reached."""

    async def run() -> str:
        database = connect(settings.database_url)
        try:
            return placing_report_of(await placed(database, settings.embed_model))
        finally:
            await database.dispose()

    return asyncio.run(run())


def bundle_fingerprint(directory: Path) -> str:
    """The fingerprint of the bundle in ``directory`` (``sameness.bundle.parse_bundle``), for an operator to name in
    ``STORY_DESK_JUDGE_VERSION``. Raises ``primitives.errors.UnusableFile`` naming the directory and the refusal."""
    return _version(str(directory), parse_bundle(files.read_bundle_dir(directory))).fingerprint


# --- story-eval: the eval sets of Story desk's calls, run on candidate models ---------------------------------------

DESK_TIME_LIMIT: Final = JudgementSettings.model_fields["model_timeout_seconds"].default
"""Story desk's own limit for a model call: what ``story-eval`` grades as ``in_time`` unless told otherwise."""


@final
@dataclass(frozen=True, slots=True)
class StoryEvalPlan:
    """What ``story-eval`` runs: ``models`` the cheapest first, the judges' model, the window the desk's own calls are
    sampled from (when a set is made), how many of each, the sample's seed, the desk's time limit for a call (graded as
    ``in_time``), how long a call may take before it counts as unanswered, how many calls run at once, and how long a
    call the gateway turns away (or that reaches no gateway) is asked again for."""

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
    patience: float


def story_eval(
    plan: StoryEvalPlan,
    *,
    project: LangfuseSettings,
    candidates: CandidateEndpointSettings,
    judges: JudgeEndpointSettings,
    version: JudgeVersion,
) -> str:
    """Make Story desk's eval sets in Langfuse when they do not exist yet (``app.eval_sets``), run every model of
    ``plan`` on each as an experiment, and answer each set's table (``evals.picks.report``), each run's link, and any
    run that could not be graded whole. ``version``: the judge version the desk runs (``JudgementSettings.version``).
    The candidates' calls go through ``candidates``, the judges' through ``judges``.

    Raises ``ValueError`` when the live environment is where experiments are traced, and
    ``evals.eval_sets.IncompleteSetError``."""
    if project.tracing_environment == EXPERIMENT_ENVIRONMENT:
        raise ValueError(f"the live traces' environment cannot be {EXPERIMENT_ENVIRONMENT!r}: experiments go there")
    from langfuse import get_client

    traced = LangfuseProject(
        host=str(project.host).rstrip("/"), public_key=project.public_key, secret_key=project.secret_key
    )
    # The experiments' scores are written in the client's environment: never the live one.
    shutdown = trace_openai(traced, environment=EXPERIMENT_ENVIRONMENT)
    sets = EvalSets(get_client(public_key=project.public_key))
    live = Project(get_client(public_key=project.public_key).api, environment=project.tracing_environment)
    place_prompt, headline_prompt = files.mechanics().place, _headline_prompt()
    rng = Random(plan.seed)  # noqa: S311 - a sample, not a secret
    place, headline = place_set(place_prompt, version), headline_set(headline_prompt)

    stocking: dict[str, str] = {}

    def stock(spec: SetSpec) -> list[SetItem]:
        calls = list(live.recorded(spec.observation, since=plan.since, until=plan.until))
        if spec is place:
            taken = asked_with(calls, place_prompt, version)
            stocking[spec.name] = stocked(calls, taken)
            return [
                *recorded_items(taken, plan.recorded_places, rng, prefer_candidates=True),
                *seed_items(files.seed_cases(), plan.seed_places_per_label, place_prompt, version),
            ]
        taken = asked_with(calls, headline_prompt)
        stocking[spec.name] = stocked(calls, taken)
        return recorded_items(taken, plan.headlines, rng, prefer_candidates=False)

    def opened(model: str, endpoint: EndpointSettings) -> Callable[[], AbstractAsyncContextManager[ReplayPort]]:
        @asynccontextmanager
        async def models() -> AsyncIterator[ReplayPort]:
            adapter = OpenAICompatibleModels(
                base_url=str(endpoint.llm_base_url),
                api_key=endpoint.llm_api_key,
                judge_model=model,
                embed_model=None,
                timeout_seconds=plan.call_timeout,
                tracing=traced,
                traced_elsewhere=True,
                no_connection_is_unavailable=True,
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
            items = sets.items(spec) or sets.make(spec, stock(spec))
            runs = [
                sets.run(
                    spec,
                    items,
                    model=model,
                    candidate=opened(model, candidates),
                    judges=opened(plan.judge_model, judges),
                    run_name=f"{model} {started:%Y-%m-%d %H:%M}",
                    time_limit=plan.time_limit,
                    concurrency=plan.concurrency,
                    patience=plan.patience,
                )
                for model in plan.models
            ]
            sources = Counter(str(item.metadata.get("source")) for item in items)
            held = ", ".join(f"{count} {source}" for source, count in sorted(sources.items()))
            outcomes = [run.outcome for run in runs if run.outcome is not None]
            made = f"; made now: {stocking[spec.name]}" if spec.name in stocking else ""
            told.append(
                picks.report(f'set "{spec.name}": {len(items)} items ({held}){made}', plan.models, outcomes, spec.bars)
            )
            for run in runs:
                notes = [] if run.outcome is not None else ["not graded whole: left out of the table"]
                notes += [f"{run.turned_away} calls turned away by the gateway, ungraded"] if run.turned_away else []
                told.append(f"  {run.model}: {run.url or 'no link'}" + "".join(f"; {note}" for note in notes))
    finally:
        shutdown()
    return "\n".join(told)
