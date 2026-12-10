"""``POST /v1/events``: the one door events come in by (interfaces §2). Order of checks, first that applies:

1. token (``Authorization: Bearer``) wrong or missing: 401;
2. ``x-hop-protocol`` is not ``PROTOCOL_VERSION``: 503 ``hop-version``;
3. ``ce_type`` has no route here: 503 ``unknown-type`` (a deploy is rolling; an old type the new image no longer
   routes is skipped with 200 and counted instead: rule 8);
4. headers or body fail the envelope's or the payload's schema: 422 with the validation summary;
5. a reply is stored for ``ce_id``: that reply, byte for byte;
6. the route's handler: ``prepare``; then, in one unit of work locked on ``ce_subject``, ``apply`` plus the stored
   reply; ``Stale`` loops up to ``MAX_ATTEMPTS``; ``ReplyAlreadyStored`` returns the first reply;
7. ``primitives.errors.Unavailable`` anywhere: 503 ``unavailable``.

Metrics (``observability``): handled count per type and outcome; last-handled time per topic (the hop's liveness
signal, tech §10)."""

from collections.abc import Sequence
from typing import Annotated, final

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import SecretStr

from contracts.protocol import ServiceName
from events.handler import Route
from persistence.ports import TransactionScope, UnitOfWork
from primitives.clock import Clock


@final
class Intake[S: TransactionScope]:
    """One app's intake. Built once in its composition root; refuses an empty token at construction."""

    def __init__(
        self,
        *,
        service: ServiceName,
        token: SecretStr,
        routes: Sequence[Route[S]],
        unit_of_work: UnitOfWork[S],
        clock: Clock,
    ) -> None:
        """Refuses an empty token and two routes for one event type. S4 adds ``copies: Sequence[CopyOf[S]]``."""
        raise NotImplementedError

    async def receive(self, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        """The whole route as a function: status and response body. The route below only adapts HTTP to it."""
        raise NotImplementedError


def install[S: TransactionScope](app: FastAPI, intake: Intake[S]) -> None:
    """Mount :data:`router` on ``app`` and bind ``intake`` for :func:`current_intake`."""
    raise NotImplementedError


async def current_intake(request: Request) -> Intake[TransactionScope]:
    """FastAPI dependency: the intake bound by :func:`install`."""
    raise NotImplementedError


router = APIRouter()


@router.post(
    "/v1/events",
    responses={
        200: {"description": "Handled: the events to write (``Handled``)"},
        401: {"description": "Wrong hop token (``Unauthorized``)"},
        422: {"description": "Never handleable; dead-letter it (``Never``)"},
        503: {"description": "Not now; deliver again (``NotNow``)"},
    },
)
async def post_event(
    request: Request, intake: Annotated[Intake[TransactionScope], Depends(current_intake)]
) -> Response:
    """Adapts the request to :meth:`Intake.receive`."""
    raise NotImplementedError
