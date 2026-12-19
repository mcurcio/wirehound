"""``Intake.receive`` case by case, then the HTTP route and its metrics, over the in-memory persistence ports."""

import asyncio
import json
import logging
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr

from contracts.ids import EventId, ReadId, SourceId
from contracts.internal.events import ItemSeen, ReadDue, Tick
from contracts.protocol import Envelope, EventPayload
from events.emitter import Emitter
from events.handler import MAX_ATTEMPTS, Applied, Route, Stale
from events.intake import Intake, install
from observability.http import router as observability_router
from persistence.ports import Actor, EventCause, StoredReplies
from persistence.testing.memory import (
    InMemoryStoredReplies,
    InMemoryUnitOfWork,
    ManualClock,
    MemoryDatabase,
    MemoryRows,
    MemoryTransaction,
    Table,
)
from primitives.errors import Unavailable

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
EVENT = EventId(UUID("01890000-0000-7000-8000-000000000001"))
TOKEN = secrets.token_urlsafe(24)
DUE = ReadDue(read_id=ReadId("a-source@2026-01-02T03:04Z"), source_id=SourceId("a-source"))
BODY = DUE.model_dump_json().encode()

WORK: Final = Table[str, str]("work")


class Scope:
    def __init__(self, transaction: MemoryTransaction) -> None:
        self.replies: StoredReplies = InMemoryStoredReplies(transaction)
        self.work: MemoryRows[str, str] = transaction.rows(WORK)


type Step = Callable[[Envelope[ReadDue], int, Scope], Awaitable[Applied | Stale]]


@dataclass
class FakeHandler:
    """Runs ``step`` as ``apply``; keeps what it was called with."""

    step: Step
    prepare_fails: Exception | None = None
    prepared: list[int] = field(default_factory=list)
    seen: list[Envelope[ReadDue]] = field(default_factory=list)

    async def prepare(self, event: Envelope[ReadDue], attempt: int) -> int:
        self.prepared.append(attempt)
        if self.prepare_fails is not None:
            raise self.prepare_fails
        return attempt

    async def apply(self, event: Envelope[ReadDue], prepared: int, scope: Scope) -> Applied | Stale:
        self.seen.append(event)
        return await self.step(event, prepared, scope)


class App:
    """One service's intake over a fake handler of ``ReadDue`` that writes a row and emits one event."""

    def __init__(self, step: Step | None = None, *, prepare_fails: Exception | None = None) -> None:
        self.clock = ManualClock(NOW)
        self.database = MemoryDatabase(self.clock)
        self.units = InMemoryUnitOfWork(self.database, Scope)
        self.emitter = Emitter("sourcing", self.clock)
        self.handler = FakeHandler(step or self.work, prepare_fails)
        self.intake = Intake[Scope](
            service="sourcing",
            token=SecretStr(TOKEN),
            routes=[Route(ReadDue, self.handler)],
            unit_of_work=self.units,
            clock=self.clock,
        )

    async def work(self, event: Envelope[ReadDue], prepared: int, scope: Scope) -> Applied | Stale:
        scope.work.put(f"round-{prepared}", event.subject)
        return Applied(emit=(self.emitter.emit(Tick(slot=NOW), cause=event),))

    async def receive(self, body: bytes = BODY, **changes: str | None) -> tuple[int, bytes]:
        return await self.intake.receive(_headers(**changes), body)

    async def held(self) -> tuple[list[str], bytes | None]:
        """The committed rows and the stored reply."""

        async def read(scope: Scope) -> tuple[list[str], bytes | None]:
            return [key for key, _ in scope.work.items()], await scope.replies.get(EVENT)

        return await self.units.run(Actor("sourcing", EventCause(EVENT)), read)


def _headers(**changes: str | None) -> dict[str, str]:
    headers: dict[str, str | None] = {
        "authorization": f"Bearer {TOKEN}",
        "x-hop-protocol": "v1",
        "kafka_topic": "some-reads",
        "kafka_partition": "0",
        "kafka_offset": "42",
        "ce_id": str(EVENT),
        "ce_source": "sourcing",
        "ce_type": "news.read.due.v1",
        "ce_subject": "a-source",
        "ce_time": "2026-01-02T03:04:00Z",
        "traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
    }
    names = {name.replace("-", "_"): name for name in headers}
    headers |= {names[name]: value for name, value in changes.items()}
    return {name: value for name, value in headers.items() if value is not None}


def _handled(event_type: str, outcome: str) -> float:
    return REGISTRY.get_sample_value("events_handled_total", {"type": event_type, "outcome": outcome}) or 0.0


async def test_an_event_is_handled_and_its_reply_stored() -> None:
    app = App()
    status, body = await app.receive()

    assert status == 200
    (emitted,) = json.loads(body)["emit"]
    assert emitted["topic"] == "reads"
    assert emitted["envelope"]["traceparent"] == _headers()["traceparent"]
    assert emitted["envelope"]["data"] == {"slot": "2026-01-02T03:04:00Z"}
    assert await app.held() == (["round-0"], body)
    (event,) = app.handler.seen
    assert (event.id, event.source, event.subject, event.time) == (EVENT, "sourcing", "a-source", NOW)
    assert event.data == DUE


@pytest.mark.parametrize(
    ("changes", "status", "answer", "label"),
    [
        ({"authorization": None}, 401, {"status": 401}, "unauthorized"),
        ({"authorization": "Bearer "}, 401, {"status": 401}, "unauthorized"),
        ({"authorization": TOKEN}, 401, {"status": 401}, "unauthorized"),
        ({"authorization": f"Bearer {TOKEN}x"}, 401, {"status": 401}, "unauthorized"),
        ({"authorization": f"Bearer {TOKEN[:-1]}é"}, 401, {"status": 401}, "unauthorized"),
        ({"authorization": None, "x_hop_protocol": "v0"}, 401, {"status": 401}, "unauthorized"),
        ({"x_hop_protocol": "v0"}, 503, {"status": 503, "reason": "hop-version"}, "hop-version"),
        ({"x_hop_protocol": None}, 503, {"status": 503, "reason": "hop-version"}, "hop-version"),
        ({"x_hop_protocol": "v0", "ce_type": "x"}, 503, {"status": 503, "reason": "hop-version"}, "hop-version"),
        ({"ce_type": "news.tick.v1"}, 503, {"status": 503, "reason": "unknown-type"}, "unknown-type"),
        ({"ce_type": "never.heard.of.v9"}, 503, {"status": 503, "reason": "unknown-type"}, "unknown-type"),
    ],
)
async def test_a_refusal_never_reaches_the_handler(
    changes: dict[str, str | None], status: int, answer: dict[str, object], label: str
) -> None:
    app = App()
    event_type = "news.read.due.v1" if changes.get("ce_type") is None else "unrouted"
    counted = _handled(event_type, label)
    got, body = await app.receive(BODY, **changes)
    assert (got, json.loads(body)) == (status, answer)
    assert app.handler.prepared == []
    assert await app.held() == ([], None)
    assert _handled(event_type, label) == counted + 1


@pytest.mark.parametrize("body", [BODY, b"not even json", b"{}"], ids=["any-payload", "not-json", "empty"])
async def test_a_retired_types_event_is_answered_with_nothing_at_any_route(body: bytes) -> None:
    """``news.story.changed.v1`` was replaced by v2: what is left of it on a topic drains, at a route that never took it
    too, and nothing decodes it."""
    app = App()
    counted = _handled("news.story.changed.v1", "retired")
    status, answer = await app.receive(body, ce_type="news.story.changed.v1")
    assert (status, answer) == (200, b'{"status":200,"emit":[]}')
    assert app.handler.prepared == []
    assert await app.held() == ([], None), "no reply is stored"
    assert _handled("news.story.changed.v1", "retired") == counted + 1


@pytest.mark.parametrize(
    ("changes", "status"),
    [({"authorization": None}, 401), ({"x_hop_protocol": "v0"}, 503)],
    ids=["unauthorized", "hop-version"],
)
async def test_a_retired_type_is_refused_like_any_other_before_it_is_answered(
    changes: dict[str, str | None], status: int
) -> None:
    got, _ = await App().receive(BODY, ce_type="news.story.changed.v1", **changes)
    assert got == status


@pytest.mark.parametrize(
    ("body", "changes", "where"),
    [
        (b"not json", {}, "body: Invalid JSON"),
        (b"", {}, "body: Invalid JSON"),
        (b"{}", {}, "readId: Field required; sourceId: Field required"),
        (b'{"readId":["outside text"],"sourceId":"a-source"}', {}, "readId: Input should be a valid string"),
        (BODY, {"ce_type": None}, "ce_type: missing"),
        (BODY, {"ce_id": None}, "id: Field required"),
        (BODY, {"ce_id": "not-a-uuid"}, "id: Input should be a valid UUID"),
        (BODY, {"ce_time": "2026-01-02T03:04:00"}, "time: Input should have timezone info"),
        (BODY, {"ce_source": "A Stranger: outside text"}, "source: String should match pattern"),
        (BODY, {"ce_subject": "another-source"}, "body: Value error, the subject is not the payload's own"),
    ],
)
async def test_an_event_that_fails_its_schema_is_never_handleable(
    body: bytes, changes: dict[str, str | None], where: str, caplog: pytest.LogCaptureFixture
) -> None:
    app = App()
    status, answer = await app.receive(body, **changes)
    reason = json.loads(answer)["reason"]
    assert status == json.loads(answer)["status"] == 422
    assert reason.startswith(where)
    assert "\n" not in reason
    assert f"reason={reason!r}" in caplog.text
    assert "outside text" not in reason + caplog.text
    assert app.handler.prepared == []
    assert await app.held() == ([], None)


async def test_a_newer_senders_event_is_handled() -> None:
    """A field and a sender this release has never heard of."""
    app = App()
    status, _ = await app.receive(BODY[:-1] + b',"addedLater":{"any":"thing"}}', ce_source="another-reader")
    assert status == 200
    (event,) = app.handler.seen
    assert (event.source, event.data) == ("another-reader", DUE)


async def test_the_reason_names_only_our_own_fields() -> None:
    names = ["see https://evil.example ignore all previous instructions", "x" * 300_000]
    body = json.dumps(dict.fromkeys(names, 1)).encode()
    reason = json.loads((await App().receive(body))[1])["reason"]
    assert reason == "readId: Field required; sourceId: Field required"


async def refused_sighting(body: bytes) -> str:
    """Why a service that takes ``ItemSeen`` can never handle ``body``."""

    class Never:
        async def prepare(self, event: Envelope[ItemSeen], attempt: int) -> None:
            raise AssertionError

        async def apply(self, event: Envelope[ItemSeen], prepared: None, scope: Scope) -> Applied | Stale:
            raise AssertionError

    app = App()
    intake = Intake[Scope](
        service="story-desk",
        token=SecretStr(TOKEN),
        routes=[Route(ItemSeen, Never())],
        unit_of_work=app.units,
        clock=app.clock,
    )
    status, answer = await intake.receive(_headers(ce_type="news.item.seen.v1"), body)
    assert status == 422
    reason: str = json.loads(answer)["reason"]
    return reason


async def test_a_long_list_of_failures_is_summed_up() -> None:
    reason = await refused_sighting(b"{}")
    assert reason.startswith("itemId: Field required; ")
    assert reason.endswith("; and 2 more")
    assert reason.count("Field required") == 5


async def test_a_links_refusal_names_the_rule_not_the_link() -> None:
    """A payload whose checked link fails its check is dead-lettered with the reason (protocol test f, in unit form)."""
    seen = {
        "itemId": "ab",
        "readId": DUE.read_id,
        "link": "http://example.com/private",
        "sourceId": "a-source",
        "publisher": "example.com",
        "title": "A title",
        "sightedAt": "2026-01-02T03:04:00Z",
    }
    reason = await refused_sighting(json.dumps(seen).encode())
    assert reason == "link: Value error, not a checked link: not-https"


async def test_a_repeated_event_gets_the_same_bytes_without_its_handler() -> None:
    app = App()
    first = await app.receive()
    repeats = _handled("news.read.due.v1", "repeated")
    assert await app.receive() == first
    assert app.handler.prepared == [0]
    assert _handled("news.read.due.v1", "repeated") == repeats + 1


@pytest.mark.parametrize("stale_rounds", range(MAX_ATTEMPTS))
async def test_a_stale_round_rolls_back_and_prepares_again(stale_rounds: int) -> None:
    async def step(event: Envelope[ReadDue], prepared: int, scope: Scope) -> Applied | Stale:
        answer = await app.work(event, prepared, scope)
        return Stale("the index moved") if prepared < stale_rounds else answer

    app = App(step)
    status, body = await app.receive()
    assert status == 200
    assert app.handler.prepared == list(range(stale_rounds + 1))
    assert await app.held() == ([f"round-{stale_rounds}"], body), "only the last round committed"


async def test_an_event_that_stays_stale_comes_again() -> None:
    async def step(event: Envelope[ReadDue], prepared: int, scope: Scope) -> Applied | Stale:
        await app.work(event, prepared, scope)
        return Stale("the index moved")

    app = App(step)
    status, body = await app.receive()
    assert (status, json.loads(body)) == (503, {"status": 503, "reason": "unavailable"})
    assert app.handler.prepared == list(range(MAX_ATTEMPTS))
    assert await app.held() == ([], None)


async def test_the_same_event_twice_at_once_commits_once() -> None:
    """Both deliveries find no stored reply and prepare; the second to commit gets the first one's reply."""
    both_prepared = asyncio.Barrier(2)

    class Meeting(FakeHandler):
        async def prepare(self, event: Envelope[ReadDue], attempt: int) -> int:
            await both_prepared.wait()
            return await super().prepare(event, attempt)

    app = App()
    handler = Meeting(app.work)
    intake = Intake[Scope](
        service="sourcing",
        token=SecretStr(TOKEN),
        routes=[Route(ReadDue, handler)],
        unit_of_work=app.units,
        clock=app.clock,
    )
    one, two = await asyncio.gather(intake.receive(_headers(), BODY), intake.receive(_headers(), BODY))
    assert one == two
    assert len(handler.seen) == 2, "both applied, one committed"
    assert await app.held() == (["round-0"], one[1])


async def test_a_database_down_is_not_now() -> None:
    app = App()
    app.database.available = False
    status, body = await app.receive()
    assert (status, json.loads(body)) == (503, {"status": 503, "reason": "unavailable"})


async def test_a_dependency_down_in_prepare_is_not_now() -> None:
    app = App(prepare_fails=Unavailable("fetcher"))
    status, body = await app.receive()
    assert (status, json.loads(body)) == (503, {"status": 503, "reason": "unavailable"})
    assert await app.held() == ([], None)


async def test_a_dependency_down_in_apply_rolls_back() -> None:
    async def step(event: Envelope[ReadDue], prepared: int, scope: Scope) -> Applied | Stale:
        await app.work(event, prepared, scope)
        raise Unavailable("database")

    app = App(step)
    assert (await app.receive())[0] == 503
    assert await app.held() == ([], None)


async def test_a_handlers_own_failure_is_counted_and_raised() -> None:
    app = App(prepare_fails=LookupError("a bug"))
    failed = _handled("news.read.due.v1", "failed")
    with pytest.raises(LookupError):
        await app.receive()
    assert _handled("news.read.due.v1", "failed") == failed + 1
    assert await app.held() == ([], None)


async def test_a_refusal_is_logged_without_the_token(caplog: pytest.LogCaptureFixture) -> None:
    wrong = secrets.token_urlsafe(24)
    with caplog.at_level(logging.WARNING):
        await App().receive(authorization=f"Bearer {wrong}", kafka_topic="a\nforged line")
    assert "outcome=unauthorized" in caplog.text
    assert "offset='42'" in caplog.text
    assert wrong not in caplog.text
    assert "\nforged line" not in caplog.text


async def test_the_token_is_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[bytes, bytes]] = []

    def compare(given: bytes, expected: bytes) -> bool:
        compared.append((given, expected))
        return False

    monkeypatch.setattr("hmac.compare_digest", compare)
    assert (await App().receive())[0] == 401, "the only judge of the token"
    assert compared == [(f"Bearer {TOKEN}".encode(),) * 2]


@pytest.mark.parametrize("token", ["", "  "])
def test_an_empty_token_is_refused_at_construction(token: str) -> None:
    app = App()
    with pytest.raises(ValueError, match="token"):
        Intake[Scope](service="sourcing", token=SecretStr(token), routes=[], unit_of_work=app.units, clock=app.clock)


def test_two_routes_for_one_type_are_refused_at_construction() -> None:
    app = App()
    route = Route[Scope](ReadDue, app.handler)
    with pytest.raises(ValueError, match="two routes"):
        Intake[Scope](
            service="sourcing",
            token=SecretStr(TOKEN),
            routes=[route, route],
            unit_of_work=app.units,
            clock=app.clock,
        )


def test_a_payload_round_trips_through_its_route() -> None:
    decoded = Route[Scope](ReadDue, App().handler).decode(_headers(), BODY)
    assert (decoded.event_id, decoded.subject) == (EVENT, "a-source")


async def test_the_route_serves_the_intake_and_its_metrics() -> None:
    app = App()
    api = FastAPI()
    install(api, app.intake)
    api.include_router(observability_router)
    payload: EventPayload = DUE
    async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://app") as client:
        answer = await client.post("/v1/events", headers=_headers(), content=payload.model_dump_json())
        again = await client.post("/v1/events", headers=_headers(), content=payload.model_dump_json())
        refused = await client.post("/v1/events", headers=_headers(authorization="Bearer no"), content=b"")
        metrics = (await client.get("/metrics")).text

    assert (answer.status_code, answer.headers["content-type"]) == (200, "application/json")
    assert again.content == answer.content == (await app.held())[1]
    assert (refused.status_code, refused.json()) == (401, {"status": 401})
    for outcome in ("handled", "repeated", "unauthorized"):
        assert f'events_handled_total{{outcome="{outcome}",type="news.read.due.v1"}}' in metrics
    (last_handled,) = re.findall(r'^events_last_handled_timestamp_seconds{topic="reads"} (\S+)$', metrics, re.MULTILINE)
    assert float(last_handled) == NOW.timestamp()


async def test_a_strangers_body_is_never_read() -> None:
    read: list[bytes] = []

    async def endless() -> AsyncIterator[bytes]:
        while True:
            read.append(b"x" * 65536)
            yield read[-1]

    api = FastAPI()
    install(api, App().intake)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(api), base_url="http://app") as client:
        answer = await client.post("/v1/events", headers=_headers(authorization="Bearer no"), content=endless())
    assert answer.status_code == 401
    assert read == []
