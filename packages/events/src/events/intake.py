"""``POST /v1/events``: the one door events come in by. Order of checks, first that applies:

1. token (``Authorization: Bearer``) wrong or missing: 401;
2. ``x-hop-protocol`` is not ``PROTOCOL_VERSION``: 503 ``hop-version``;
3. ``ce_type`` is retired (``contracts.catalog.RETIRED``): 200 with nothing emitted, nothing stored and nothing
   decoded (outcome ``retired``), at every route, so that what is left of it on a topic drains;
4. ``ce_type`` has no route here: 503 ``unknown-type`` (a deploy is rolling);
5. headers (a missing ``ce_type`` included) or body fail the envelope's or the payload's schema: 422 with the
   validation summary, which is logged too;
6. a reply is stored for ``ce_id``: that reply, byte for byte;
7. the route's handler: ``prepare``; then, in one unit of work locked on ``ce_subject``, ``apply`` plus the stored
   reply; ``Stale`` loops up to ``MAX_ATTEMPTS``; ``ReplyAlreadyStored`` returns the first reply;
8. ``primitives.errors.Unavailable`` anywhere: 503 ``unavailable``.

Metrics (``observability``): handled count per type and outcome; last-handled time per topic (the hop's liveness
signal)."""

import hmac
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated, Final, Literal, final

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from prometheus_client import Counter, Gauge
from pydantic import AfterValidator, SecretStr, ValidationError
from pydantic_core import ErrorDetails

from contracts.catalog import RETIRED
from contracts.protocol import (
    PROTOCOL_VERSION,
    EventType,
    Handled,
    HopHeader,
    Never,
    NotNow,
    RenderedReply,
    RetiredEventType,
    ServiceName,
    Unauthorized,
    render_reply,
)
from events.handler import MAX_ATTEMPTS, Applied, Delivery, Route, Stale
from persistence.ports import Actor, EventCause, ReplyAlreadyStored, TransactionScope, UnitOfWork
from primitives.clock import Clock
from primitives.errors import Unavailable

_LOG: Final = logging.getLogger(__name__)

type _Outcome = Literal[
    "handled",
    "repeated",
    "retired",
    "unauthorized",
    "hop-version",
    "unknown-type",
    "invalid",
    "unavailable",
    "kept-stale",
    "failed",
]
"""``kept-stale``: every round ended ``Stale`` (answered 503 ``unavailable``); ``failed``: the handler raised."""

_HANDLED: Final = Counter("events_handled", "Events taken at the event route", ["type", "outcome"])
_LAST_HANDLED: Final = Gauge(
    "events_last_handled_timestamp_seconds", "When an event of the topic was last answered 200", ["topic"]
)
_UNROUTED: Final = "unrouted"
"""The ``type`` label of an event with no route here: a label never takes a value from outside."""

_SUMMARISED_ERRORS: Final = 5

_NOTHING: Final = render_reply(Handled(emit=()))
"""The answer to a retired type's event: handled, with nothing to emit. Never stored: nothing was done."""


def _not_empty(token: SecretStr) -> SecretStr:
    if not token.get_secret_value().strip():
        raise ValueError("the hop token is empty")
    return token


HopToken = Annotated[SecretStr, AfterValidator(_not_empty)]
"""The form of a service's hop token in its settings, so that the start names the setting an empty one is in."""


@final
class _RolledBack(Exception):
    """Carries ``Stale`` out of the unit of work, so its transaction rolls back."""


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
        """Refuses an empty token and two routes for one event type."""
        self._routes: dict[str, Route[S]] = {route.event_type: route for route in routes}
        if len(self._routes) != len(routes):
            raise ValueError("two routes for one event type")
        self._service = service
        self._authorization = f"Bearer {_not_empty(token).get_secret_value()}".encode()
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def receive(self, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        """The whole route as a function: status and response body. The route below only adapts HTTP to it."""
        given = headers.get(HopHeader.TYPE, "")
        route = self._routes.get(given)
        retired = next((each for each in RETIRED if each == given), None)
        try:
            outcome, reply = await self._answer(route, retired, headers, body)
        except Exception:
            self._count(route, "failed", headers)
            raise
        self._count(
            route, outcome, headers, refusal=reply.reason if isinstance(reply, Never) else None, retired=retired
        )
        if isinstance(reply, bytes):
            return 200, reply
        return reply.status, reply.model_dump_json().encode()

    async def _answer(
        self, route: Route[S] | None, retired: RetiredEventType | None, headers: dict[str, str], body: bytes
    ) -> tuple[_Outcome, RenderedReply | Unauthorized | NotNow | Never]:
        if not self.authorized(headers):
            return "unauthorized", Unauthorized()
        if headers.get(HopHeader.PROTOCOL) != PROTOCOL_VERSION:
            return "hop-version", NotNow(reason="hop-version")
        if retired is not None:
            return "retired", _NOTHING
        if route is None:
            if HopHeader.TYPE not in headers:
                return "invalid", Never(reason=f"{HopHeader.TYPE}: missing")
            return "unknown-type", NotNow(reason="unknown-type")
        try:
            delivery = route.decode(headers, body)
        except ValidationError as error:
            return "invalid", Never(reason=_summary(error))
        try:
            return await self._handle(delivery)
        except Unavailable:
            return "unavailable", NotNow(reason="unavailable")

    def authorized(self, headers: dict[str, str]) -> bool:
        """Constant-time, over the bytes as they came (an HTTP header value is decoded as Latin-1)."""
        given = headers.get(HopHeader.AUTHORIZATION, "").encode("latin-1", "backslashreplace")
        return hmac.compare_digest(given, self._authorization)

    async def _handle(self, delivery: Delivery[S]) -> tuple[_Outcome, RenderedReply | NotNow]:
        actor = Actor(service=self._service, cause=EventCause(delivery.event_id))

        async def stored(scope: S) -> RenderedReply | None:
            return await scope.replies.get(delivery.event_id)

        reply = await self._unit_of_work.run(actor, stored)
        if reply is not None:
            return "repeated", reply
        for attempt in range(MAX_ATTEMPTS):
            apply = await delivery.prepare(attempt)
            try:
                reply = await self._unit_of_work.run(actor, _committing(delivery, apply), subject=delivery.subject)
            except _RolledBack:
                continue
            except ReplyAlreadyStored:
                reply = await self._unit_of_work.run(actor, stored)
                if reply is None:
                    raise
                return "repeated", reply
            return "handled", reply
        return "kept-stale", NotNow(reason="unavailable")

    def _count(
        self,
        route: Route[S] | None,
        outcome: _Outcome,
        headers: dict[str, str],
        *,
        refusal: str | None = None,
        retired: RetiredEventType | None = None,
    ) -> None:
        """``refusal``: why the event can never be handled. It goes into the log, so it never holds outside text.
        ``retired``: the event's type, when it is one of ours that is retired; a label never takes a value from
        outside."""
        event_type: EventType | RetiredEventType | str = (
            retired if retired is not None else _UNROUTED if route is None else route.event_type
        )
        _HANDLED.labels(type=event_type, outcome=outcome).inc()
        if outcome == "retired":
            return
        if route is not None and outcome in ("handled", "repeated"):
            _LAST_HANDLED.labels(topic=route.topic).set(self._clock.now().timestamp())
            return
        _LOG.warning(
            "event not handled: outcome=%s type=%s id=%r topic=%r partition=%r offset=%r%s",
            outcome,
            event_type,
            headers.get(HopHeader.ID),
            headers.get(HopHeader.TOPIC),
            headers.get(HopHeader.PARTITION),
            headers.get(HopHeader.OFFSET),
            "" if refusal is None else f" reason={refusal!r}",
        )


def _committing[S: TransactionScope](
    delivery: Delivery[S], apply: Callable[[S], Awaitable[Applied | Stale]]
) -> Callable[[S], Awaitable[RenderedReply]]:
    """The work of one transaction: the handler's ``apply`` and its stored reply, together or not at all (rule 2)."""

    async def work(scope: S) -> RenderedReply:
        match await apply(scope):
            case Stale(reason=reason):
                raise _RolledBack(reason)
            case Applied(emit=emit):
                reply = render_reply(Handled(emit=emit))
                await scope.replies.put(delivery.event_id, reply)
                return reply

    return work


def _summary(error: ValidationError) -> str:
    """One line for the dead letter's reason and the log: where and what, never the refused value. A field we
    do not know is ignored, so every name in it is one of ours."""
    errors = error.errors(include_url=False, include_context=False, include_input=False)
    shown = "; ".join(f"{_place(each)}: {each['msg']}" for each in errors[:_SUMMARISED_ERRORS])
    more = len(errors) - _SUMMARISED_ERRORS
    return " ".join((f"{shown}; and {more} more" if more > 0 else shown).split())


def _place(error: ErrorDetails) -> str:
    return ".".join(str(part) for part in error["loc"]) or "body"


def install[S: TransactionScope](app: FastAPI, intake: Intake[S]) -> None:
    """Mount :data:`router` on ``app`` and bind ``intake`` for :func:`current_intake`."""
    app.state.intake = intake
    app.include_router(router)


async def current_intake(request: Request) -> Intake[TransactionScope]:
    """FastAPI dependency: the intake bound by :func:`install`."""
    intake: Intake[TransactionScope] = request.app.state.intake
    return intake


router = APIRouter()


@router.post("/v1/events", include_in_schema=False)  # the hop's alone: no caller of the service has its token
async def post_event(
    request: Request, intake: Annotated[Intake[TransactionScope], Depends(current_intake)]
) -> Response:
    """Adapts the request to :meth:`Intake.receive`. A stranger's body is never read: it could be of any size."""
    headers = dict(request.headers)
    status, body = await intake.receive(headers, await request.body() if intake.authorized(headers) else b"")
    return Response(body, status_code=status, media_type="application/json")
