"""The command line, one entrypoint for the one image (its name is set once, in the root ``pyproject.toml``).

``<cli> serve <service> [--host H] [--port P]``  run one service's app under uvicorn (settings from the environment)
``<cli> migrate <service>``                      apply the service's Alembic revisions, then exit
``<cli> prune-replies <service> --older-than-days D``  forget the replies stored longer ago than that, then exit
``<cli> republish sourcing --layer articles --since <time>``  put a layer's records again in the outbox, then exit
``<cli> check-sources <file>``                   parse and check a source list, then exit (non-zero on a bad entry)
``<cli> store-eval``                             run the seed cases through Story desk on a scratch store, then exit
``<cli> placing-report``                         print what Story desk's recorded placements asked the judge, then exit
``<cli> judge-version <directory>``              print the fingerprint of the judge version bundle there, then exit
``<cli> evals-setup``                            write the prompts' quality checks into the Langfuse project, then exit
``<cli> evals-check --hours H``                  score the headline rules on the last H hours' headlines, then exit
``<cli> evals-queue --days D --size N``          queue up to N calls judged in the last D days for review
``<cli> digest-eval --models A,B,C``             compare models for Digest desk's fact extraction, then exit
``<cli> story-eval --models A,B --judge-model J --from T --until T  run Story desk's eval sets on each model

``<service>`` is one of ``sourcing``, ``fetcher``, ``story-desk``, ``consumer-api``, ``interest-desk``,
``author-tools``, ``digest-desk``; the Fetcher and Author tools have no database, so ``migrate`` takes neither.
Settings that cannot be used exit 1, naming each variable and never its value. So does a file they name, in one line
that says what is wrong with it."""

import argparse
import logging
import os
import sys
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timedelta
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

import uvicorn
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from observability.tracing import TracingSettings
from primitives.errors import Unavailable, UnusableFile

if TYPE_CHECKING:
    from evals.project import Project

type ServiceArg = Literal[
    "sourcing", "fetcher", "story-desk", "consumer-api", "interest-desk", "author-tools", "digest-desk"
]
type _MigratedService = Literal["sourcing", "story-desk", "consumer-api", "interest-desk", "digest-desk"]

_SETTINGS: Final[dict[ServiceArg, str]] = {
    "sourcing": "SourcingSettings",
    "fetcher": "FetcherSettings",
    "story-desk": "StoryDeskSettings",
    "consumer-api": "ConsumerApiSettings",
    "interest-desk": "InterestDeskSettings",
    "author-tools": "AuthorToolsSettings",
    "digest-desk": "DigestDeskSettings",
}
"""Each service's settings class, in its ``main`` module beside ``create_app``."""

_PORT: Final = 8000


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``argv`` (``sys.argv[1:]`` when ``None``) and run the command; the exit status."""
    arguments = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # They log every request's URL, and a private feed's URL is a credential. The model client brings the second.
    for client in ("httpx", "httpx2"):
        logging.getLogger(client).setLevel(logging.WARNING)
    match arguments.command:
        case "serve":
            return _serve(arguments.service, host=arguments.host, port=arguments.port)
        case "migrate":
            return _migrate(arguments.service)
        case "prune-replies":
            return _prune_replies(arguments.service, older_than=timedelta(days=arguments.older_than_days))
        case "republish":
            return _republish(arguments.service, layer=arguments.layer, since=arguments.since)
        case "store-eval":
            return _store_eval()
        case "placing-report":
            return _placing_report()
        case "judge-version":
            return _judge_version(arguments.directory)
        case "evals-setup":
            return _evals_setup()
        case "evals-check":
            return _evals_check(timedelta(hours=arguments.hours))
        case "evals-queue":
            return _evals_queue(timedelta(days=arguments.days), size=arguments.size)
        case "digest-eval":
            return _digest_eval(arguments)
        case "story-eval":
            return _story_eval(arguments)
        case _:
            return _check_sources(arguments.file)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one of the news services, or prepare what it needs.")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run one service (settings from the environment)")
    serve.add_argument("service", choices=get_args(ServiceArg.__value__))
    serve.add_argument("--host", default="127.0.0.1", help="the address to listen on (default: %(default)s)")
    serve.add_argument("--port", type=int, default=_PORT, help="the port to listen on (default: %(default)s)")

    migrate = commands.add_parser("migrate", help="bring one service's database to this version, then exit")
    migrate.add_argument("service", choices=get_args(_MigratedService.__value__))

    prune = commands.add_parser("prune-replies", help="forget one service's old stored replies, then exit")
    prune.add_argument("service", choices=get_args(_MigratedService.__value__))
    prune.add_argument(
        "--older-than-days",
        type=_days,
        required=True,
        help="has to exceed the time Kafka may keep an event of the service's input topics, or its work can be lost: "
        "retention.ms and segment.ms together, 14 days by Kafka's defaults",
    )

    republish = commands.add_parser(
        "republish",
        help="put a layer's records, saved at or after a time, in the service's outbox, then exit: the running "
        "service's ticks send them, for a consumer that starts later than the topic keeps its records",
    )
    republish.add_argument("service", choices=["sourcing"])
    republish.add_argument("--layer", choices=["articles"], required=True)
    republish.add_argument("--since", type=_instant, required=True, help="an ISO 8601 time with its offset")

    check = commands.add_parser("check-sources", help="check a source list, then exit")
    check.add_argument("file", type=Path)

    commands.add_parser(
        "store-eval",
        help="place the shipped seed cases with the configured models on an empty scratch store "
        "(STORE_EVAL_DATABASE_URL) and print what the desk gets wrong, then exit (Story desk's model and judge "
        "settings from the environment; every case costs a few model calls)",
    )
    commands.add_parser(
        "placing-report",
        help="print how many stories Story desk's recorded placements were offered, and how many placements each "
        "STORY_DESK_JOIN_DISTANCE would have joined without the judge, then exit (STORY_DESK_DATABASE_URL, "
        "STORY_DESK_EMBED_MODEL; reads only, asks no model)",
    )
    judge_version = commands.add_parser(
        "judge-version", help="print the fingerprint of a judge version bundle, for STORY_DESK_JUDGE_VERSION"
    )
    judge_version.add_argument("directory", type=Path)
    commands.add_parser(
        "evals-setup",
        help="make the Langfuse project's score configs, judges, evaluation rules and review queue match this "
        "version (LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, EVALS_JUDGE_MODEL, EVALS_LLM_BASE_URL, "
        "EVALS_LLM_API_KEY), then exit",
    )
    evals_check = commands.add_parser(
        "evals-check", help="score headline_rules on the headlines traced in the last hours, then exit"
    )
    evals_check.add_argument("--hours", type=_hours, default=2)
    evals_queue = commands.add_parser(
        "evals-queue",
        help="put calls the judges graded in the last days in the owner's review queue, failed ones first, then exit",
    )
    evals_queue.add_argument("--days", type=_days, default=7)
    evals_queue.add_argument("--size", type=_calls, default=15, help="the most calls to add (default: %(default)s)")
    digest_eval = commands.add_parser(
        "digest-eval",
        help="run the same cases through Digest desk's fact extraction with each model, verify and score what each "
        "keeps, print a table and the cheapest model that passes, then exit. Settings: DIGEST_DESK_MODEL_BASE_URL, "
        "DIGEST_DESK_MODEL_API_KEY, DIGEST_DESK_VERIFY_MODEL, DIGEST_EVAL_EMBED_MODEL; LANGFUSE_HOST, "
        "LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY to add traced cases; EVALS_LLM_BASE_URL, EVALS_LLM_API_KEY with "
        "--judge-model. Every case costs a model call per model, kept in --out: a second run makes no call twice",
    )
    digest_eval.add_argument(
        "--models",
        type=_models,
        required=True,
        help="the candidate models, three at least, comma-separated, the most expensive first: the cheapest that "
        "passes is the last one that does",
    )
    digest_eval.add_argument(
        "--cases", type=_calls, default=20, help="traced cases to sample beside the traps (default: %(default)s)"
    )
    digest_eval.add_argument("--days", type=_days, default=7, help="how far back to sample (default: %(default)s)")
    digest_eval.add_argument("--seed", type=int, default=0, help="the sample's seed (default: %(default)s)")
    digest_eval.add_argument(
        "--out",
        type=Path,
        default=Path("digest-eval.json"),
        help="the results file: the cases and every answer, with the articles' text; a run goes on from it (default: "
        "%(default)s, in the working directory; git ignores digest-eval*.json and *.digest-eval.json)",
    )
    digest_eval.add_argument(
        "--verify-timeout",
        type=_seconds,
        default=600.0,
        help="seconds the verifier, the embeddings and the judge may take per call (default: %(default)s)",
    )
    digest_eval.add_argument(
        "--judge-model", help="grade each model's kept facts with the facts_grounded judge, with this model"
    )
    story_eval = commands.add_parser(
        "story-eval",
        help="make Story desk's eval sets in Langfuse (placement and headline: its own calls from the window, and "
        "labelled seed cases) unless they exist, run each model on each as a Langfuse experiment, print each set's "
        "counts, the cheapest model that passes and the near ties, then exit. Settings: LANGFUSE_HOST, "
        "LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_TRACING_ENVIRONMENT (the live traces'); "
        "EVALS_CANDIDATES_LLM_BASE_URL and EVALS_CANDIDATES_LLM_API_KEY, which the candidates' calls go through; "
        "EVALS_LLM_BASE_URL and EVALS_LLM_API_KEY, which the judges' calls go through. Model "
        "calls: (recorded places + 3 x seed places + headlines) per model, one more try for an answer that does not "
        "fit, and the judges' calls",
    )
    story_eval.add_argument(
        "--models",
        type=_candidates,
        required=True,
        help="the candidate models, comma-separated, the cheapest first: the pick is the first that passes",
    )
    story_eval.add_argument("--judge-model", required=True, help="the judges' model")
    story_eval.add_argument(
        "--from", dest="since", type=_instant, required=True, help="the start of the window the desk's calls are from"
    )
    story_eval.add_argument("--until", type=_instant, required=True, help="the end of that window")
    story_eval.add_argument(
        "--places", type=_calls, default=12, help="the desk's placements in the set (default: %(default)s)"
    )
    story_eval.add_argument(
        "--seed-places",
        type=_calls,
        default=4,
        help="labelled seed cases of each label (same, follows, new) in the placement set (default: %(default)s)",
    )
    story_eval.add_argument(
        "--headlines", type=_calls, default=15, help="the desk's headlines in the set (default: %(default)s)"
    )
    story_eval.add_argument("--seed", type=int, default=0, help="the sample's seed (default: %(default)s)")
    story_eval.add_argument(
        "--time-limit",
        type=_seconds,
        help="the desk's limit for a call, graded as in_time (default: the desk's own, "
        "STORY_DESK_MODEL_TIMEOUT_SECONDS's default)",
    )
    story_eval.add_argument(
        "--judge-bundle",
        type=Path,
        help="the judge version's bundle the desk runs (STORY_DESK_JUDGE_BUNDLE), with --judge-version; "
        "the shipped default without them",
    )
    story_eval.add_argument("--judge-version", help="the fingerprint the desk names (STORY_DESK_JUDGE_VERSION)")
    story_eval.add_argument(
        "--call-timeout",
        type=_seconds,
        default=300.0,
        help="how long a call may take before it counts as unanswered (default: %(default)s)",
    )
    story_eval.add_argument(
        "--patience",
        type=_seconds,
        default=240.0,
        help="how long a call the gateway turns away, or that reaches no gateway, is asked again for "
        "(default: %(default)s)",
    )
    story_eval.add_argument(
        "--concurrency",
        type=_calls,
        default=1,
        help="calls sent at once (default: %(default)s, so in_time times one call at a time, as the desk sends them)",
    )
    return parser


def _candidates(text: str) -> tuple[str, ...]:
    models = tuple(each.strip() for each in text.split(","))
    if not all(models) or len(set(models)) < len(models):
        raise ValueError("model names, each once, comma-separated")
    return models


def _hours(text: str) -> int:
    hours = int(text)
    if hours < 1:
        raise ValueError("at least one hour")
    return hours


def _days(text: str) -> int:
    days = int(text)
    if days < 1:
        raise ValueError("at least one day")
    return days


def _calls(text: str) -> int:
    calls = int(text)
    if calls < 1:
        raise ValueError("at least one call")
    return calls


MIN_MODELS: Final = 3
"""``digest-eval``'s consensus facts are those two models kept: with two models, each holds a fact of each, so neither
can miss one and the missed share measures nothing."""


def _models(text: str) -> tuple[str, ...]:
    models = tuple(each.strip() for each in text.split(","))
    if not all(models) or len(set(models)) < len(models):
        raise ValueError("model names, each once, comma-separated")
    if len(models) < MIN_MODELS:
        raise argparse.ArgumentTypeError(
            f"{MIN_MODELS} models at least: a consensus fact is one two models kept, so with two neither can miss one"
        )
    return models


def _seconds(text: str) -> float:
    seconds = float(text)
    if not seconds > 0:
        raise ValueError("more than zero seconds")
    return seconds


def _instant(text: str) -> datetime:
    instant = datetime.fromisoformat(text)
    if instant.tzinfo is None:
        raise ValueError("a time with its offset")
    return instant


def _republish(service: Literal["sourcing"], *, layer: str, since: datetime) -> int:
    from sourcing.main import republish

    try:
        settings = _DatabaseSettings(_env_prefix=_env_prefix(service))
    except ValidationError as error:
        return _fail(_unusable(service, error, (_DatabaseSettings, _env_prefix(service))))
    count = republish(settings.database_url, layer=layer, since=since)
    print(f"{service}: {count} {layer} put in the outbox; the next ticks send them")
    return 0


def _fail(problem: str) -> int:
    print(problem, file=sys.stderr)
    return 1


def _serve(service: ServiceArg, *, host: str, port: int) -> int:
    try:
        app = _app(service)
    except ValidationError as error:
        settings = getattr(import_module(f"{_package(service)}.main"), _SETTINGS[service])
        return _fail(_unusable(service, error, (settings, _env_prefix(service)), (TracingSettings, "")))
    except UnusableFile as error:
        return _fail(f"{service} cannot start: {error}")
    uvicorn.run(app, host=host, port=port, log_config=None)
    return 0


def _app(service: ServiceArg) -> FastAPI:
    """Loaded by name, and only the one served: no process holds another service's parsers or drivers."""
    main_module = import_module(f"{_package(service)}.main")
    app: FastAPI = main_module.create_app(getattr(main_module, _SETTINGS[service])())
    return app


class _DatabaseSettings(BaseSettings):
    """The one setting ``migrate`` and ``prune-replies`` need, under the service's own prefix: the same variable
    ``serve`` reads."""

    model_config = SettingsConfigDict(frozen=True)

    database_url: SecretStr


def _prune_replies(service: _MigratedService, *, older_than: timedelta) -> int:
    from persistence.sqlalchemy.pruning import prune_stored_replies

    try:
        settings = _DatabaseSettings(_env_prefix=_env_prefix(service))
    except ValidationError as error:
        return _fail(_unusable(service, error, (_DatabaseSettings, _env_prefix(service))))
    tables = import_module(f"{_package(service)}.adapters.tables").SHARED
    pruned = prune_stored_replies(settings.database_url, tables, older_than=older_than)
    print(f"{service}: {pruned} stored replies forgotten")
    return 0


def _migrate(service: _MigratedService) -> int:
    from persistence.sqlalchemy.migrations import upgrade_to_head

    try:
        settings = _DatabaseSettings(_env_prefix=_env_prefix(service))
    except ValidationError as error:
        return _fail(_unusable(service, error, (_DatabaseSettings, _env_prefix(service))))
    package = import_module(_package(service))
    upgrade_to_head(settings.database_url, Path(package.__path__[0]) / "migrations")
    return 0


def _check_sources(file: Path) -> int:
    from sourcing.adapters.source_file import load_source_list

    try:
        load_source_list(file)
    except UnusableFile as error:
        return _fail(str(error))
    print(f"{file}: ok")
    return 0


def _store_eval() -> int:
    """``story_desk.main.store_eval`` with ``StoreEvalSettings()``: unusable settings named as ``serve`` names them
    (``STORE_EVAL_DATABASE_URL`` and ``TRACER`` by their own names, without the service's prefix); ``UnusableFile``,
    ``Unavailable`` and ``StoreNotEmpty`` in one line; exit 1."""
    from story_desk.app.store_eval import StoreNotEmpty
    from story_desk.main import StoreEvalSettings, store_eval

    try:
        settings = StoreEvalSettings()
        TracingSettings()  # the store eval reads it too: refused here, before the scratch store is touched
    except ValidationError as error:
        return _fail(
            _unusable("store-eval", error, (StoreEvalSettings, _env_prefix("story-desk")), (TracingSettings, ""))
        )
    try:
        told = store_eval(settings)
    except (UnusableFile, Unavailable, StoreNotEmpty) as error:
        return _fail(f"store-eval cannot run: {error}")
    print(told)
    return 0


def _placing_report() -> int:
    """``story_desk.main.placing_report`` printed; unusable settings as ``serve`` names them, a database that cannot
    be reached in one line; exit 1."""
    from story_desk.main import PlacingReportSettings, placing_report

    try:
        settings = PlacingReportSettings()
    except ValidationError as error:
        return _fail(_unusable("placing-report", error, (PlacingReportSettings, _env_prefix("story-desk"))))
    try:
        told = placing_report(settings)
    except Unavailable as error:
        return _fail(f"placing-report cannot run: {error}")
    print(told)
    return 0


def _judge_version(directory: Path) -> int:
    """``story_desk.main.bundle_fingerprint`` printed alone on a line; an ``UnusableFile`` in one line, exit 1."""
    from story_desk.main import bundle_fingerprint

    try:
        fingerprint = bundle_fingerprint(directory)
    except UnusableFile as error:
        return _fail(str(error))
    print(fingerprint)
    return 0


def _evals_project() -> "tuple[Project, Callable[[], None]] | str":
    """The project ``LangfuseSettings`` names and the call that ends its client, or why it cannot be reached."""
    from langfuse import Langfuse

    from evals.project import Project
    from evals.settings import LangfuseSettings

    try:
        settings = LangfuseSettings()
    except ValidationError as error:
        return _unusable("evals", error, (LangfuseSettings, "LANGFUSE_"))
    client = Langfuse(
        base_url=str(settings.host).rstrip("/"),
        public_key=settings.public_key,
        secret_key=settings.secret_key.get_secret_value(),
        tracing_enabled=False,
    )
    return Project(client.api, environment=settings.tracing_environment), client.shutdown


def _evals_setup() -> int:
    """Each step and how it ended, one a line; exit 1 when a step is a duplicate or a judge is paused."""
    from evals.project import JudgePausedError
    from evals.settings import SetupSettings

    try:
        settings = SetupSettings()
    except ValidationError as error:
        return _fail(_unusable("evals-setup", error, (SetupSettings, "EVALS_")))
    match _evals_project():
        case str() as problem:
            return _fail(problem)
        case (project, close):
            pass
    try:
        outcomes = project.setup(
            judge_model=settings.judge_model,
            llm_base_url=str(settings.llm_base_url).rstrip("/"),
            llm_key=settings.llm_api_key.get_secret_value,
            sampling=settings.sampling,
        )
    except JudgePausedError as error:
        return _fail(f"evals-setup: a judge is paused ({error}); resume it in Langfuse (Evaluators)")
    finally:
        close()
    for outcome in outcomes:
        print(f"evals-setup: {outcome.step} {outcome.status}" + (f" ({outcome.note})" if outcome.note else ""))
    return 1 if any(outcome.status in ("duplicate", "skipped") for outcome in outcomes) else 0


def _evals_check(window: timedelta) -> int:
    from primitives.system_clock import SystemClock

    match _evals_project():
        case str() as problem:
            return _fail(problem)
        case (project, close):
            pass
    try:
        report = project.check_headlines(since=SystemClock().now() - window)
    finally:
        close()
    print(
        f"evals-check: {report.scored} headlines scored, {report.broken} broke a rule, {report.unreadable} unreadable"
    )
    return 0


def _evals_queue(window: timedelta, *, size: int) -> int:
    """Exit 1 when the queue is missing (``evals-setup`` makes it)."""
    from random import Random

    from evals.project import QueueMissingError
    from primitives.system_clock import SystemClock

    match _evals_project():
        case str() as problem:
            return _fail(problem)
        case (project, close):
            pass
    try:
        report = project.fill_queue(since=SystemClock().now() - window, size=size, rng=Random())  # noqa: S311 - a sample, not a secret
    except QueueMissingError as error:
        return _fail(f"evals-queue: {error}; run evals-setup")
    finally:
        close()
    print(f"evals-queue: {report.judged} calls judged, {report.failed} failed a judge, {report.added} added")
    return 0


_LANGFUSE: Final = ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def _digest_eval(arguments: argparse.Namespace) -> int:
    """``digest_desk.main.digest_eval``: unusable settings named as ``serve`` names them; traced cases only when a
    Langfuse project is named (none of ``_LANGFUSE`` set: the traps alone); ``UnusableFile``, ``Unavailable`` and
    ``CannotScore`` in one line; exit 1."""
    from digest_desk.app.model_eval import GROUNDED_JUDGE, CannotScore
    from digest_desk.main import DigestEvalSettings, EvalJudge, digest_eval
    from evals.rubric import judge_prompt
    from evals.settings import JudgeEndpointSettings
    from primitives.system_clock import SystemClock

    try:
        settings = DigestEvalSettings()
        endpoint = JudgeEndpointSettings() if arguments.judge_model else None
    except ValidationError as error:
        read = ((DigestEvalSettings, _env_prefix("digest-desk")), (JudgeEndpointSettings, "EVALS_"))
        return _fail(_unusable("digest-eval", error, *read))
    judge = None
    if endpoint is not None:
        judge = EvalJudge(
            model=arguments.judge_model,
            base_url=str(endpoint.llm_base_url).rstrip("/"),
            api_key=endpoint.llm_api_key,
            template=judge_prompt(GROUNDED_JUDGE),
        )
    traced: Callable[[str], Iterator[dict[str, Any]]] | None = None
    close: Callable[[], None] = lambda: None  # noqa: E731 - nothing to end without a project
    if any(os.environ.get(name) for name in _LANGFUSE):
        match _evals_project():
            case str() as problem:
                return _fail(problem)
            case (project, ends):
                close = ends
                traced = partial(project.data_blocks, since=SystemClock().now() - timedelta(days=arguments.days))
    try:
        told = digest_eval(
            settings,
            models=arguments.models,
            out=arguments.out,
            verify_timeout=arguments.verify_timeout,
            judge=judge,
            traced=traced,
            size=arguments.cases,
            seed=arguments.seed,
        )
    except (UnusableFile, Unavailable, CannotScore) as error:
        return _fail(f"digest-eval cannot run: {error}")
    finally:
        close()
    print(told)
    return 0


def _story_eval(arguments: argparse.Namespace) -> int:
    """``story_desk.main.story_eval``: unusable settings named; a refused environment or an incomplete run in one
    line; exit 1."""
    from evals.eval_sets import IncompleteSetError
    from evals.settings import CandidateEndpointSettings, JudgeEndpointSettings, LangfuseSettings
    from sameness.version import VersionFingerprint
    from story_desk.main import DESK_TIME_LIMIT, StoryEvalPlan, judge_version, story_eval

    try:
        project, candidates, judges = LangfuseSettings(), CandidateEndpointSettings(), JudgeEndpointSettings()
    except ValidationError as error:
        read = (
            (LangfuseSettings, "LANGFUSE_"),
            (CandidateEndpointSettings, "EVALS_CANDIDATES_"),
            (JudgeEndpointSettings, "EVALS_"),
        )
        return _fail(_unusable("story-eval", error, *read))
    if arguments.until <= arguments.since:
        return _fail("story-eval: --until must come after --from")
    if (arguments.judge_bundle is None) != (arguments.judge_version is None):
        return _fail("story-eval: --judge-bundle and --judge-version go together")
    try:
        version = judge_version(
            arguments.judge_bundle,
            None if arguments.judge_version is None else VersionFingerprint(arguments.judge_version),
        )
    except UnusableFile as error:
        return _fail(f"story-eval cannot run: {error}")
    plan = StoryEvalPlan(
        models=arguments.models,
        judge_model=arguments.judge_model,
        since=arguments.since,
        until=arguments.until,
        recorded_places=arguments.places,
        seed_places_per_label=arguments.seed_places,
        headlines=arguments.headlines,
        seed=arguments.seed,
        time_limit=arguments.time_limit or DESK_TIME_LIMIT,
        call_timeout=arguments.call_timeout,
        concurrency=arguments.concurrency,
        patience=arguments.patience,
    )
    try:
        told = story_eval(plan, project=project, candidates=candidates, judges=judges, version=version)
    except (ValueError, IncompleteSetError) as error:
        return _fail(f"story-eval cannot run: {error}")
    print(told)
    return 0


def _package(service: ServiceArg) -> str:
    return service.replace("-", "_")


def _env_prefix(service: ServiceArg) -> str:
    return f"{_package(service).upper()}_"


def _unusable(command: str, error: ValidationError, *settings: tuple[type[BaseSettings], str]) -> str:
    """Each refused setting by the name it is set under. Never the value: pydantic's own message prints the
    environment it read, secrets included.

    ``settings`` are the classes the command reads, each with the prefix it is read under; the one that refused is
    the error's title. A field with an alias of its own (``STORE_EVAL_DATABASE_URL``) is named by it, unprefixed."""
    prefix, aliases = "", set[str]()
    for each, its_prefix in settings:
        if each.__name__ == error.title:
            prefix, aliases = its_prefix, {field.alias for field in each.model_fields.values() if field.alias}
    problems = error.errors(include_url=False, include_context=False, include_input=False)
    lines = [f"{command} cannot start:"]
    for problem in problems:
        match [str(part) for part in problem["loc"]]:
            case []:
                # A rule about several settings is nobody's own; its message names them.
                lines.append(f"  {problem['msg']}")
            case [field, *rest]:
                name = field if field in aliases else f"{prefix}{field.upper()}"
                lines.append(f"  {'_'.join([name, *rest]).upper()}: {problem['msg']}")
    return "\n".join(lines)
