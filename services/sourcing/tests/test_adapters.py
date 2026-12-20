"""The source-list file, the Fetcher client, the revisions and the composed app."""

import asyncio
import gzip
import json
import secrets
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import AnyHttpUrl, SecretStr
from sqlalchemy import create_engine, text

import sourcing
from checked_line.untrusted import UntrustedText
from contracts.ids import SourceId, Url
from contracts.internal.fetch import (
    EntriesResult,
    Entry,
    FeedRequest,
    FetchFailed,
    FetchOk,
    RateLimited,
    TooLarge,
)
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.testing.postgres import fresh_database
from primitives.errors import Unavailable
from primitives.result import Err, Ok
from primitives.system_clock import SystemClock
from sourcing.adapters.fetcher_client import MAX_ANSWER_BYTES, HttpFetcher
from sourcing.adapters.source_file import FileSourceList, SourceListError, load_source_list
from sourcing.adapters.tables import SourcingBase
from sourcing.domain.sources import period_of, read_id_of
from sourcing.main import SourcingSettings, create_app

pytestmark = pytest.mark.anyio

MIGRATIONS: Final = Path(sourcing.__file__).parent / "migrations"
SOURCES: Final = """\
# What this install reads.
sources:
  - id: trending
    url: https://github.com/trending
    kind: listing
    extractor: github-trending
    link: repo
    every_minutes: 60

  - id: weekly
    url: https://example.com/trending?key=hush-hush
    kind: listing
    extractor: github-trending
    link: repo
    every_minutes: 15

  - id: a-feed
    url: https://news.example.com/feed
    kind: feed
    link: headline-link
    every_minutes: 30
    max_age_days: 2
"""


def write(folder: Path, text: str) -> Path:
    path = folder / "sources.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_source_list_is_loaded(tmp_path: Path) -> None:
    sources = load_source_list(write(tmp_path, SOURCES))
    weekly = sources.get(SourceId("weekly"))
    assert weekly is not None
    assert (weekly.kind, weekly.every_minutes, weekly.max_age_days) == ("listing", 15, 7)
    feed = sources.get(SourceId("a-feed"))
    assert feed is not None
    assert (feed.kind, feed.link, feed.max_age_days) == ("feed", "headline-link", 2)
    assert [source.id for source in sources.all()] == ["trending", "weekly", "a-feed"]
    assert sources.get(SourceId("gone")) is None


@pytest.mark.parametrize(
    ("before", "after", "line", "problem"),
    [
        (
            "    kind: listing\n    extractor",
            "    kind: list\n    extractor",
            10,
            "kind: Input should be 'feed' or 'listing'",
        ),
        ("    extractor: github-trending\n", "", 10, "a listing needs an extractor"),
        ("    kind: listing\n", "    kind: feed\n", 10, "a feed takes no extractor"),
        ("link: repo", "link: linked-article", 10, "link: Input should be 'entry', 'headline-link' or 'repo'"),
        ("max_age_days: 2", "max_age_days: 0", 17, "max_age_days: "),
        ("every_minutes: 15", "every_minutes: '15'", 10, "every_minutes: "),
        ("every_minutes: 15", "every_minute: 15", 10, "every_minute: "),
        ("id: weekly", "id: trending", 10, "already has the id 'trending'"),
        ("id: weekly", "id: A Feed", 10, "id: "),
        ("  - id: weekly\n", "  - just text\n  - id: weekly\n", 10, "entry: "),
        ("kind: listing", "kind: [listing", 13, "not YAML"),
        ("kind: listing", "kind: \x07", 12, "not YAML"),
        ("every_minutes: 15", r'every_minutes: "\UFFFFFFFF hush-hush"', 15, "not YAML"),
        ("every_minutes: 15", r'every_minutes: "\hush-hush"', 15, "not YAML"),
        ("every_minutes: 15", "every_minutes: !!bool hush-hush", 10, "not YAML"),
        ("every_minutes: 15", "every_minutes: !!timestamp hush-hush", 10, "not YAML"),
        ("every_minutes: 15", "every_minutes: 2026-99-99", 10, "not YAML"),
        ("every_minutes: 15", "every_minutes: !hush-hush 15", 15, "not YAML"),
        ("every_minutes: 15", "every_minutes: *hush-hush", 15, "not YAML"),
        ("every_minutes: 15", "every_minutes: " + "[" * 5000, 15, "not YAML"),
        ("sources:", "source:", 2, "unknown key 'source'"),
        ("# What this install reads.", "name: mine", 1, "unknown key 'name'"),
        ("# What this install reads.", "? [hush-hush]\n: mine", 1, "a key that is no word"),
    ],
)
def test_a_bad_entry_is_named_by_its_line(tmp_path: Path, before: str, after: str, line: int, problem: str) -> None:
    start, _, end = SOURCES.rpartition(before)  # the last one: the second entry's, where both have it
    path = write(tmp_path, f"{start}{after}{end}")
    with pytest.raises(SourceListError) as raised:
        load_source_list(path)
    assert str(raised.value).startswith(f"{path}:{line}: ")
    assert problem in str(raised.value)
    assert "hush-hush" not in str(raised.value)


@pytest.mark.parametrize("text", ["", "# nothing\n", "- id: a\n", "sources: 3\n", "sources:\n", "{}\n"])
def test_a_file_of_another_shape_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(SourceListError, match=r"sources\.yaml:\d+: .*`sources:`"):
        load_source_list(write(tmp_path, text))


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SourceListError, match="cannot be read"):
        load_source_list(tmp_path / "none.yaml")


def test_two_sources_with_one_id_are_refused(tmp_path: Path) -> None:
    source = load_source_list(write(tmp_path, SOURCES)).get(SourceId("weekly"))
    assert source is not None
    with pytest.raises(SourceListError):
        FileSourceList([source, source])


REQUEST: Final = FeedRequest(url=Url("https://example.com/feed"))


def fetcher(answer: httpx.Response | Exception, seen: list[httpx.Request] | None = None) -> HttpFetcher:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        # One made with its whole content counts as read: send it as it would come.
        return (
            httpx.Response(answer.status_code, stream=httpx.ByteStream(answer.content)) if answer.is_closed else answer
        )

    return HttpFetcher(httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://fetcher:8000"))


async def test_the_fetchers_answer_is_a_result() -> None:
    result = EntriesResult(
        kind="feed", final_url=REQUEST.url, entries=(Entry(link=None, title=UntrustedText("a title")),)
    )
    seen: list[httpx.Request] = []
    answer = httpx.Response(200, text=FetchOk(result=result).model_dump_json())
    assert await fetcher(answer, seen).fetch(REQUEST) == Ok(result)
    assert (seen[0].method, str(seen[0].url)) == ("POST", "http://fetcher:8000/v1/fetch")
    assert json.loads(seen[0].content) == {"kind": "feed", "url": "https://example.com/feed"}

    refusal = RateLimited(retry_after_seconds=60)
    answer = httpx.Response(200, text=FetchFailed(error=refusal).model_dump_json())
    assert await fetcher(answer).fetch(REQUEST) == Err(refusal)


async def test_a_proxy_that_would_compress_the_answer_is_asked_not_to() -> None:
    """Packed, every answer would be none, and every fetch come again."""

    def compressing(request: httpx.Request) -> httpx.Response:
        body = FetchOk(result=EntriesResult(kind="feed", final_url=REQUEST.url, entries=())).model_dump_json().encode()
        packs = "gzip" in request.headers.get("accept-encoding", "")
        headers = {"content-encoding": "gzip"} if packs else {}
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(gzip.compress(body) if packs else body))

    client = httpx.AsyncClient(transport=httpx.MockTransport(compressing), base_url="http://fetcher:8000")
    assert isinstance(await HttpFetcher(client).fetch(REQUEST), Ok)


async def test_an_answer_too_large_to_hold_is_an_outcome_and_is_not_read_on() -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        while True:
            sent += 64 * 1024
            yield b" " * 64 * 1024

    answer = httpx.Response(200, content=endless())
    assert await fetcher(answer).fetch(REQUEST) == Err(TooLarge(limit_bytes=MAX_ANSWER_BYTES))
    assert sent <= MAX_ANSWER_BYTES + 64 * 1024


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500),
        httpx.Response(422, json={"detail": []}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"outcome": "maybe"}),
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
    ],
)
async def test_a_fetcher_that_itself_fails_is_unavailable(answer: httpx.Response | Exception) -> None:
    with pytest.raises(Unavailable, match="fetcher"):
        await fetcher(answer).fetch(REQUEST)


def test_the_revisions_build_the_mapped_schema() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), SourcingBase.metadata) == []
        engine.dispose()


HELD_AT_0002: Final = """
INSERT INTO items VALUES ('i', 'https://example.com/a', 's', 'example.com', now(), 'a', now(), 'a');
INSERT INTO evidence VALUES ('i', 1, 'A title', 'A text', true, 1, '[]', now(), 'a', now(), 'a');
"""


def test_evidence_held_before_the_picture_has_none(tmp_path: Path) -> None:
    before = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, before, ignore=shutil.ignore_patterns("r0003_*", "r0004_*", "__pycache__"))
    with fresh_database() as url:
        upgrade_to_head(url, before)
        engine = create_engine(url.get_secret_value())
        with engine.begin() as connection:
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0002"
            for statement in filter(str.strip, HELD_AT_0002.split(";")):
                connection.execute(text(statement))
        upgrade_to_head(url, MIGRATIONS)
        with engine.connect() as connection:
            held = connection.execute(text("SELECT title, image, refuses FROM evidence")).one()
            assert tuple(held) == ("A title", None, [])
        engine.dispose()


def settings(database_url: SecretStr, source_list: Path, token: str) -> SourcingSettings:
    return SourcingSettings(
        database_url=database_url,
        hop_token=SecretStr(token),
        fetcher_url=AnyHttpUrl("http://127.0.0.1:1"),
        source_list=source_list,
    )


async def test_the_app_answers_a_tick_and_reports_its_work(tmp_path: Path) -> None:
    token = secrets.token_urlsafe(24)
    headers = {
        "authorization": f"Bearer {token}",
        "x-hop-protocol": "v1",
        "ce_id": "01890000-0000-7000-8000-000000000001",
        "ce_source": "clock",
        "ce_type": "news.tick.v1",
        "ce_subject": "tick",
        "ce_time": "2026-01-02T03:00:00Z",
    }
    with fresh_database() as url:
        await asyncio.to_thread(upgrade_to_head, url, MIGRATIONS)
        app = create_app(settings(url, write(tmp_path, SOURCES), token))
        transport = httpx.ASGITransport(app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://a") as client,
        ):
            before = SystemClock().now()
            answer = await client.post("/v1/events", headers=headers, json={"slot": "2026-01-02T03:00:00Z"})
            due = [event["envelope"]["data"] for event in answer.json()["emit"]]
            assert [read["sourceId"] for read in due] == ["trending", "weekly", "a-feed"]
            trending = load_source_list(write(tmp_path, SOURCES)).get(SourceId("trending"))
            assert trending is not None
            assert due[0]["readId"] in {
                read_id_of(trending.id, period_of(trending, now)) for now in (before, SystemClock().now())
            }
            # The Fetcher does not answer: not now, and the event comes again.
            read = headers | {"ce_id": "01890000-0000-7000-8000-000000000002", "ce_type": "news.read.due.v1"}
            read["ce_subject"] = "trending"
            assert (await client.post("/v1/events", headers=read, json=due[0])).status_code == 503
            assert (await client.get("/healthz")).status_code == 200
            figures = (await client.get("/metrics")).text
    assert 'events_handled_total{outcome="handled",type="news.tick.v1"} 1.0' in figures
    assert 'events_last_handled_timestamp_seconds{topic="ticks"}' in figures
    assert "waiting_work_parked 0.0" in figures


def test_a_bad_source_list_stops_the_start(tmp_path: Path) -> None:
    bad = write(tmp_path, SOURCES.replace("every_minutes: 15", "every_minutes: 0"))
    with pytest.raises(SourceListError, match=":10: "):
        create_app(settings(SecretStr("postgresql+psycopg://nobody@127.0.0.1:1/none"), bad, "a-token"))
