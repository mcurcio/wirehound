"""The command line, one entrypoint for the one image (its name is set once, in the root ``pyproject.toml``).

``<cli> serve <service> [--host H] [--port P]``  run one service's app under uvicorn (settings from the environment)
``<cli> migrate <service>``                      apply the service's Alembic revisions, then exit
``<cli> prune-replies <service> --older-than-days D``  forget the replies stored longer ago than that, then exit
``<cli> check-sources <file>``                   parse and check a source list, then exit (non-zero on a bad entry)
``<cli> evaluate-placement [--pairs FILE]``      measure Story desk's judgement on labelled pairs, then exit

``<service>`` is one of ``sourcing``, ``fetcher``, ``story-desk``, ``consumer-api``; the Fetcher has no database, so
``migrate`` does not take it. Settings that cannot be used exit 1, naming each variable and never its value. So does a
file they name, in one line that says what is wrong with it."""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from typing import Final, Literal, get_args

import uvicorn
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from primitives.errors import Unavailable, UnusableFile

type ServiceArg = Literal["sourcing", "fetcher", "story-desk", "consumer-api"]
type _MigratedService = Literal["sourcing", "story-desk", "consumer-api"]

_SETTINGS: Final[dict[ServiceArg, str]] = {
    "sourcing": "SourcingSettings",
    "fetcher": "FetcherSettings",
    "story-desk": "StoryDeskSettings",
    "consumer-api": "ConsumerApiSettings",
}
"""Each service's settings class, in its ``main`` module beside ``create_app``."""

_PORT: Final = 8000

_PAIRS: Final = Path("services/story_desk/evaluation/pairs.yaml")
"""In a checkout of the project; the image does not hold it."""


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
        case "evaluate-placement":
            return _evaluate_placement(arguments.pairs)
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

    check = commands.add_parser("check-sources", help="check a source list, then exit")
    check.add_argument("file", type=Path)

    evaluate = commands.add_parser(
        "evaluate-placement",
        help="ask the configured models about labelled pairs of items and print what they get wrong, then exit "
        "(Story desk's model settings from the environment; every pair costs a few model calls)",
    )
    evaluate.add_argument("--pairs", type=Path, default=_PAIRS, help="the file of pairs (default: %(default)s)")
    return parser


def _days(text: str) -> int:
    days = int(text)
    if days < 1:
        raise ValueError("at least one day")
    return days


def _fail(problem: str) -> int:
    print(problem, file=sys.stderr)
    return 1


def _serve(service: ServiceArg, *, host: str, port: int) -> int:
    try:
        app = _app(service)
    except ValidationError as error:
        return _fail(_unusable(service, error))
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
        return _fail(_unusable(service, error))
    tables = import_module(f"{_package(service)}.adapters.tables").SHARED
    pruned = prune_stored_replies(settings.database_url, tables, older_than=older_than)
    print(f"{service}: {pruned} stored replies forgotten")
    return 0


def _migrate(service: _MigratedService) -> int:
    from persistence.sqlalchemy.migrations import upgrade_to_head

    try:
        settings = _DatabaseSettings(_env_prefix=_env_prefix(service))
    except ValidationError as error:
        return _fail(_unusable(service, error))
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


def _evaluate_placement(pairs: Path) -> int:
    main_module = import_module("story_desk.main")
    try:
        print(main_module.evaluate_placement(main_module.JudgementSettings(), pairs))
    except ValidationError as error:
        return _fail(_unusable("story-desk", error))
    except (UnusableFile, Unavailable) as error:
        return _fail(str(error))
    return 0


def _package(service: ServiceArg) -> str:
    return service.replace("-", "_")


def _env_prefix(service: ServiceArg) -> str:
    return f"{_package(service).upper()}_"


def _unusable(service: ServiceArg, error: ValidationError) -> str:
    """Each refused setting by the name it is set under. Never the value: pydantic's own message prints the
    environment it read, secrets included."""
    problems = error.errors(include_url=False, include_context=False, include_input=False)
    lines = [f"{service} cannot start:"]
    for problem in problems:
        name = "_".join(map(str, problem["loc"])).upper()
        # A rule about several settings is nobody's own; its message names them.
        lines.append(f"  {_env_prefix(service)}{name}: {problem['msg']}" if name else f"  {problem['msg']}")
    return "\n".join(lines)
