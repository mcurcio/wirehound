"""The published stack, once per run: ``compose.yaml`` as a stranger starts it, with ``tests/e2e/compose.yaml`` over it.

The tests share it, so each reads a source of its own (``SOURCES``), whose items no other test sees, and none asserts on
what it did not make. The clock reads every new source once, within its first minute. That read fails, because the
recorded web keeps each list closed until its test opens it (``Stack.open_list``): a source's items are first
seen by its test. They wait for what they expect, never for a time to pass."""

import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import psycopg
import pytest
import yaml
from psycopg import sql
from testcontainers.compose import DockerCompose

from contracts.ids import ReadId, SourceId
from contracts.internal.events import ReadDue
from contracts.protocol import EventPayload, LogicalTopic
from primitives.system_clock import SystemClock

ROOT: Final = Path(__file__).parents[2]
DEADLINE_SECONDS: Final = 60.0

ONCE_BY_THE_CLOCK: Final = 29_000_000
"""Minutes: a period of 55 years. After its first read of a source the clock does not come back to it, and the test asks
for the reads it wants by name."""
LISTING: Final = {"kind": "listing", "extractor": "github-trending", "link": "repo", "every_minutes": ONCE_BY_THE_CLOCK}
SOURCES: Final = [
    {"id": "trending", "url": "https://github.com/trending"} | LISTING,
    *(
        {"id": name, "url": f"https://github.com/trending?rows={rows}&of={name}"} | LISTING
        for name, rows in (
            ("protocol-a", 1),
            ("protocol-b", 3),
            ("protocol-c", 3),
            ("protocol-interest", 1),
            ("protocol-digest", 1),
        )
    ),
    {
        "id": "feed",
        "url": "https://news.example.com/feed",
        "kind": "feed",
        "link": "entry",
        "every_minutes": ONCE_BY_THE_CLOCK,
    },
]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """The test that kills the broker goes last: after it, Kafka holds each group's partitions for a hop's lost session
    for 45 s, which the next test would spend waiting."""
    items.sort(key=lambda item: item.path.name == "test_protocol_c.py")


@dataclass(frozen=True, slots=True)
class Event:
    """One record on a topic."""

    topic: str
    partition: int
    offset: int
    headers: Mapping[str, Any]
    """Kafka's headers, and the position and key as ``kafka_*``."""
    data: Any

    @property
    def id(self) -> str:
        return str(self.headers["ce_id"])

    @property
    def type(self) -> str:
        return str(self.headers["ce_type"])

    @property
    def subject(self) -> str:
        return str(self.headers["ce_subject"])


def _eventually[T](check: Callable[[], T | None], what: str, *, seconds: float = DEADLINE_SECONDS) -> T:
    """The first answer of ``check`` that is neither ``None`` nor ``False``, for what can only be asked again."""
    deadline = time.monotonic() + seconds
    while True:
        answer = check()
        if answer is not None and answer is not False:
            return answer
        if time.monotonic() > deadline:
            pytest.fail(f"not within {seconds:.0f} s: {what}")
        time.sleep(0.2)


class Tap:
    """Every event on every topic so far. A re-read after a broker restart adds nothing: a position is seen once."""

    def __init__(self, command: Sequence[str]) -> None:
        self._seen: dict[tuple[str, int, int], Event] = {}
        self._changed = threading.Condition()
        self._process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, text=True)  # noqa: S603
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            if not line.startswith('{"'):
                continue
            record = json.loads(line)
            headers = record["headers"]
            topic, partition, offset = headers["kafka_topic"], headers["kafka_partition"], headers["kafka_offset"]
            event = Event(topic, partition, offset, headers, json.loads(record["tapped"]))
            with self._changed:
                self._seen[topic, partition, offset] = event
                self._changed.notify_all()

    def on(self, topic: str, event_type: str | None = None, **data: object) -> list[Event]:
        """The events on ``topic``, of one type, whose payload has every field given."""
        with self._changed:
            return self._matching(topic, event_type, data)

    def _matching(self, topic: str, event_type: str | None, data: Mapping[str, object]) -> list[Event]:
        return [
            event
            for event in self._seen.values()
            if event.topic == topic
            and event_type in (None, event.type)
            and data.items() <= {name: value for name, value in event.data.items() if name in data}.items()
        ]

    def until(
        self,
        count: int,
        topic: str,
        event_type: str | None = None,
        *,
        seconds: float = DEADLINE_SECONDS,
        **data: object,
    ) -> list[Event]:
        """Wait for at least ``count`` events that :meth:`on` would find."""
        with self._changed:
            if not self._changed.wait_for(lambda: len(self._matching(topic, event_type, data)) >= count, seconds):
                found = len(self._matching(topic, event_type, data))
                pytest.fail(f"not within {seconds:.0f} s: {count} of {event_type} {data} on {topic}; {found} came")
            return self._matching(topic, event_type, data)

    def close(self) -> None:
        self._process.kill()
        self._process.wait()


class Held:
    """Sourcing, stopped inside one event's transaction at the moment it stores the reply: every write of the work is
    made, none is committed. The test holds a lock the insert needs; nothing in the service knows."""

    def __init__(self, connection: psycopg.Connection, stack: "Stack") -> None:
        self._connection = connection
        self._stack = stack

    def until_stopped(self, subject: str) -> None:
        """Wait until the transaction of ``subject``'s event waits for this lock."""
        _eventually(
            lambda: self._stack.sourcing_row(
                """SELECT true FROM pg_locks WHERE locktype = 'advisory' AND granted
                   AND (classid::bigint << 32) | objid::bigint = hashtextextended(%s, 0)
                   AND %s = ANY (pg_blocking_pids(pid))""",
                subject,
                self._connection.info.backend_pid,
            ),
            f"Sourcing storing its reply to the event of {subject}",
        )

    def let_go(self) -> None:
        self._connection.rollback()


class Stack:
    eventually = staticmethod(_eventually)

    def __init__(self, compose: DockerCompose, environment: Mapping[str, str]) -> None:
        self._compose = compose
        self._environment = environment
        self._http = httpx.Client(timeout=10)
        self._clock = SystemClock()
        self.tap = Tap([*compose.compose_command_property, "logs", "--follow", "--no-log-prefix", "tap"])

    def compose(self, *command: str) -> str:
        """``docker compose <command>``'s output."""
        done = subprocess.run(  # noqa: S603
            [*self._compose.compose_command_property, *command], cwd=ROOT, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, f"docker compose {' '.join(command)}: {done.stderr}"
        return done.stdout

    def start(self, *services: str) -> None:
        """Start what a test stopped, and wait until it is healthy."""
        self.compose("up", "--no-deps", "--no-recreate", "--wait", *services)

    def url(self, service: str, port: int) -> str:
        return f"http://127.0.0.1:{self._compose.get_service_port(service, port)}"

    def send(self, topic: str, data: object, *, key: str, headers: Mapping[str, str]) -> None:
        """Put one event on ``topic``; on return the broker has it."""
        event = {"topic": topic, "key": key, "headers": dict(headers), "data": data}
        self._http.post(f"{self.url('producer', 4195)}/events", json=event).raise_for_status()

    def emit(self, payload: EventPayload, *, data: object | None = None) -> UUID:
        """Send ``payload`` as its own service would; ``data`` replaces the body, to send a broken one."""
        topic: LogicalTopic = payload.event_topic
        event_id = self._clock.new_id()
        headers = {
            "ce_id": str(event_id),
            "ce_source": "sourcing",
            "ce_type": payload.event_type,
            "ce_subject": payload.subject(),
            "ce_time": self._clock.now().isoformat(),
        }
        body = payload.model_dump(mode="json") if data is None else data
        self.send(topic, body, key=payload.subject(), headers=headers)
        return event_id

    def read(self, source_id: str, slot: str) -> tuple[UUID, str]:
        """Ask for one read of a source: the event's id and the read's."""
        read = ReadDue(read_id=ReadId(f"{source_id}@{slot}"), source_id=SourceId(source_id))
        return self.emit(read), read.read_id

    def open_list(self, source_id: str) -> None:
        """Have the source's list answer from now on. Before that, wait for the clock's one read of it, which fails."""
        outcome = self.eventually(
            lambda: self.sourcing_row("SELECT outcome FROM reads WHERE source_id = %s", source_id),
            f"the clock's read of {source_id}",
            seconds=120,  # its tick comes within a minute
        )
        assert outcome == "http-status"
        url = urlsplit(next(str(source["url"]) for source in SOURCES if source["id"] == source_id))
        path = f"{url.path}?{url.query}" if url.query else url.path
        self._http.post(f"{self.url('web', 8000)}/open", json={"path": path}).raise_for_status()

    @contextmanager
    def replies_held(self) -> Iterator[Held]:
        with self._sourcing_database() as connection:
            # Admits the read that looks for a stored reply; refuses the insert of one.
            connection.execute("LOCK TABLE stored_replies IN SHARE MODE")
            yield Held(connection, self)

    def stored_reply(self, event_id: UUID) -> Any:
        """Sourcing's committed reply to an event, once there is one."""
        body = _eventually(
            lambda: self.sourcing_row("SELECT body FROM stored_replies WHERE event_id = %s", event_id),
            f"the stored reply to {event_id}",
        )
        return json.loads(body)

    def sourcing_row(self, query: str, *values: object) -> Any:
        """The first column of the first row Sourcing's database answers, or ``None``."""
        with self._sourcing_database() as connection:
            row = connection.execute(sql.SQL(query), values).fetchone()
            return None if row is None else row[0]

    def _sourcing_database(self) -> psycopg.Connection:
        return psycopg.connect(
            host="127.0.0.1",
            port=self._compose.get_service_port("postgres", 5432),
            dbname="sourcing",
            user="postgres",
            password=self._environment["POSTGRES_PASSWORD"],
        )

    def pages_asked_for(self) -> list[str]:
        pages: list[str] = self._http.get(f"{self.url('web', 8000)}/requests").json()
        return pages

    def fail_page(self, path: str, *, times: int) -> None:
        self._http.post(f"{self.url('web', 8000)}/fail", json={"path": path, "times": times}).raise_for_status()

    def fetch(self, request: Mapping[str, str]) -> httpx.Response:
        """Ask the Fetcher itself, as Sourcing would."""
        return self._http.post(f"{self.url('fetcher', 8000)}/v1/fetch", json=request, timeout=60)

    def calls(self) -> dict[str, list[dict[str, str]]]:
        """The trial hop's calls of the scripted app: each event's, by its id, as the headers each carried."""
        calls: dict[str, list[dict[str, str]]] = self._http.get(f"{self.url('web', 8000)}/calls").json()
        return calls

    def metric(self, service: str, sample: str) -> float:
        """One sample of a service's ``/metrics``; 0 when it has none yet."""
        lines = self._http.get(f"{self.url(service, 8000)}/metrics").text.splitlines()
        return next((float(line.split()[-1]) for line in lines if line.rpartition(" ")[0] == sample), 0.0)

    @property
    def public_url(self) -> str:
        """Where readers are told the feed is, when only its port was set."""
        return f"http://localhost:{self._environment['FEED_PORT']}"

    def feed(self, *, if_none_match: str | None = None) -> httpx.Response:
        return self._http.get(
            f"{self.url('consumer-api', 8000)}/feed.atom",
            auth=("reader", self._environment["FEED_PASSWORD"]),
            headers={} if if_none_match is None else {"if-none-match": if_none_match},
        )

    def interest_feed(self) -> httpx.Response:
        return self._http.get(
            f"{self.url('consumer-api', 8000)}/interest.atom", auth=("reader", self._environment["FEED_PASSWORD"])
        )

    def write_profile(self, profile: Mapping[str, object]) -> httpx.Response:
        """``PUT /v1/profile`` as the example install's author."""
        return self._http.put(
            f"{self.url('interest-desk', 8000)}/v1/profile",
            json=profile,
            auth=("author", self._environment["AUTHOR_PASSWORD"]),
        )

    def tool(self, name: str, arguments: Mapping[str, object]) -> Any:
        """One MCP tool call on Author tools, as the install's gateway makes it: its structured result."""
        answer = self._http.post(
            f"{self.url('author-tools', 8000)}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            headers={
                "accept": "application/json, text/event-stream",
                "authorization": f"Bearer {self._environment['AUTHOR_TOOLS_TOKEN']}",
                "mcp-protocol-version": "2025-06-18",
            },
        )
        answer.raise_for_status()
        return answer.json()["result"]

    def committed(self, group: str) -> dict[tuple[str, int], int]:
        """A consumer group's committed offsets, as the broker holds them."""
        described = self._kafka("kafka-consumer-groups.sh", "--describe", "--offsets", "--group", group)
        rows = [line.split() for line in described.splitlines() if line.startswith(f"{group} ")]
        return {(topic, int(partition)): int(at) for _, topic, partition, at, *_ in rows if at != "-"}

    def until_caught_up(self, group: str) -> None:
        """Wait until a consumer group has acknowledged every event there is now: all that they led to is written by
        then."""
        ends = {place: end for place, (_, end) in self._offsets(group).items()}
        _eventually(
            lambda: all(at >= ends.get(place, 0) for place, (at, _) in self._offsets(group).items()),
            f"{group} done with its events",
        )

    def until_placed(self) -> None:
        """Wait until every item event so far is stored, every stored item is tried, and what that told is written."""
        self.until_caught_up("story-desk")
        _eventually(lambda: self._to_place() == 0, "every item placed")
        self.until_caught_up("story-desk-placing")

    def _to_place(self) -> float:
        """Of every age. A missing count fails: read as 0, the wait would end before anything was placed."""
        lines = self._http.get(f"{self.url('story-desk', 8000)}/metrics").text.splitlines()
        counts = [float(line.split()[-1]) for line in lines if line.startswith("story_desk_items_to_place{")]
        assert counts, lines
        return sum(counts)

    def _offsets(self, group: str) -> dict[tuple[str, str], tuple[int, int]]:
        """How far the group has acknowledged each partition, and where the partition ends."""
        described = self._kafka("kafka-consumer-groups.sh", "--describe", "--offsets", "--group", group)
        rows = [line.split() for line in described.splitlines() if line.startswith(f"{group} ")]
        assert rows, described
        return {(topic, part): (0 if at == "-" else int(at), int(end)) for _, topic, part, at, end, *_ in rows}

    def create_topic(self, topic: str) -> None:
        self._kafka("kafka-topics.sh", "--create", "--topic", topic)

    def _kafka(self, tool: str, *arguments: str) -> str:
        return self.compose(
            "exec", "-T", "kafka", f"/opt/kafka/bin/{tool}", "--bootstrap-server", "localhost:9092", *arguments
        )

    def close(self) -> None:
        self.tap.close()
        self._http.close()


@pytest.fixture(scope="session")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    if shutil.which("docker") is None:
        pytest.fail("the end-to-end tests need Docker")
    directory = tmp_path_factory.mktemp("stack")
    environment = _prepare(directory)
    project = environment["COMPOSE_PROJECT_NAME"]
    compose = DockerCompose(
        ROOT,
        compose_file_name=["compose.yaml", "tests/e2e/compose.yaml"],
        env_file=str(directory / ".env"),
        build=True,
    )
    try:
        with compose:
            running = Stack(compose, environment)
            try:
                yield running
            finally:
                running.close()
                if keep := os.environ.get("E2E_LOGS"):
                    Path(keep).write_text(running.compose("logs", "--timestamps"), encoding="utf-8")
    finally:
        subprocess.run(["docker", "image", "rm", f"{project}-app"], capture_output=True, check=False)  # noqa: S603, S607


def _prepare(directory: Path) -> dict[str, str]:
    """What an install makes, with the published script; then the tests' source list, certificate and free ports."""
    subprocess.run([ROOT / "examples/setup.sh", directory], check=True, capture_output=True)  # noqa: S603
    sources = directory / "sources.yaml"
    sources.write_text(yaml.safe_dump({"sources": SOURCES}), encoding="utf-8")
    web = directory / "web"
    web.mkdir()
    request = ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "2", "-subj", "/CN=github.com"]
    certificate = [
        "-addext",
        "subjectAltName=DNS:github.com,DNS:news.example.com",
        "-keyout",
        str(web / "key.pem"),
        "-out",
        str(web / "cert.pem"),
    ]
    subprocess.run(["openssl", *request, *certificate], check=True, capture_output=True)  # noqa: S603, S607
    served = web / "web.pem"
    served.write_bytes((web / "key.pem").read_bytes() + (web / "cert.pem").read_bytes())
    with (directory / ".env").open("a", encoding="utf-8") as env:
        env.write(
            f"COMPOSE_PROJECT_NAME=e2e-{secrets.token_hex(4)}\nSOURCE_LIST={sources}\nFEED_PORT=0\nAUTHOR_PORT=0\nTOOLS_PORT=0\n"
        )
    for path in (web, sources, served, web / "cert.pem"):
        path.chmod(0o755 if path.is_dir() else 0o644)  # the containers run as another user
    lines = (directory / ".env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if not line.startswith("#"))
