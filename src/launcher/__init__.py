"""The command line, one entrypoint for the one image (its name is set once, in the root ``pyproject.toml``).

``<cli> serve <service> [--host H] [--port P]``  run one service's app under uvicorn (settings from the environment)
``<cli> migrate <service>``                      apply the service's Alembic revisions, then exit
``<cli> check-sources <file>``                   parse and check a source list, then exit (non-zero on a bad entry)
``<cli> request-replay <service> <topic>``       record an operator replay ask for a copy (S4)

``<service>`` is one of ``sourcing``, ``fetcher``, ``story-desk``, ``consumer-api``."""

from collections.abc import Sequence
from typing import Literal

type ServiceArg = Literal["sourcing", "fetcher", "story-desk", "consumer-api"]


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``argv`` (``sys.argv[1:]`` when ``None``) and run the command; the exit status."""
    raise NotImplementedError
