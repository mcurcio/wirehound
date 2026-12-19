"""``POST /v1/fetch`` on recorded pages: GitHub's current markup, with invented repositories and text."""

import asyncio
import importlib
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from multiprocessing import forkserver
from pathlib import Path
from types import ModuleType
from typing import Final, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from pydantic import TypeAdapter

from checked_line.line import CheckedLine, check_line
from contracts.ids import ExtractorName, Url
from contracts.internal.fetch import (
    EntriesResult,
    FetchError,
    FetchFailed,
    FetchOk,
    FetchResponse,
    FetchTimeout,
    PageResult,
    Unparseable,
)
from fetcher.adapters import isolation
from fetcher.adapters.isolation import SeparateProcess
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.adapters.routes import install
from fetcher.app.fetch import FetchUseCase
from fetcher.domain.limits import FetchLimits
from fetcher.main import FetcherSettings, create_app
from fetcher.ports import EntriesParser, Page, PageClient, PageText
from observability.http import router as observability_router
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

pytestmark = pytest.mark.anyio

FIXTURES: Final = Path(__file__).parent / "fixtures"
TRENDING: Final = "https://github.com/trending"
REPO: Final = "https://github.com/sable-otter/otterlint"
RESPONSE: Final[TypeAdapter[FetchOk | FetchFailed]] = TypeAdapter(FetchResponse)


class RecordedPages:
    """``PageClient`` over a fixture per address; any other address gives no answer."""

    def __init__(self, pages: dict[str, str], *, robots: tuple[str, ...] = ()) -> None:
        self.pages = pages
        self.robots = robots
        self.fetched: list[str] = []

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        self.fetched.append(url)
        if url not in self.pages:
            return Err(FetchTimeout())
        body = (FIXTURES / self.pages[url]).read_bytes()
        return Ok(Page(final_url=url, content_type="text/html; charset=utf-8", body=body, robots=self.robots))


def apart(*, seconds: float = 20, at_once: int = 2) -> SeparateProcess:
    return SeparateProcess(limits=FetchLimits(parse_seconds=seconds), at_once=at_once)


def use_case(
    client: PageClient,
    listings: dict[ExtractorName, EntriesParser] | None = None,
    *,
    seconds: float = 20,
    at_once: int = 8,
) -> FetchUseCase:
    return FetchUseCase(
        client=client,
        feeds=FeedparserFeeds(),
        listings={"github-trending": GitHubTrendingListing()} if listings is None else listings,
        articles=TrafilaturaArticles(),
        readmes=GitHubReadme(),
        isolation=apart(seconds=seconds),
        at_once=at_once,
    )


async def post(app: FastAPI, body: object) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fetcher") as client:
        return await client.post("/v1/fetch", json=body)


async def fetch(client: RecordedPages, body: object) -> FetchOk | FetchFailed:
    app = FastAPI()
    install(app, use_case(client))
    response = await post(app, body)
    assert response.status_code == 200
    return RESPONSE.validate_json(response.content)


def listing() -> dict[str, str]:
    return {"kind": "listing", "url": TRENDING, "extractor": "github-trending"}


def readme(name: str = "otterlint") -> dict[str, object]:
    return {"kind": "readme", "repo": {"owner": "sable-otter", "name": name}}


async def test_the_trending_page_gives_every_repository_in_page_order() -> None:
    pages = RecordedPages({TRENDING: "github_trending.html"})
    answer = await fetch(pages, listing())
    assert isinstance(answer, FetchOk)
    assert isinstance(answer.result, EntriesResult)
    assert (answer.result.kind, answer.result.final_url) == ("listing", TRENDING)
    links = [entry.link for entry in answer.result.entries]
    assert len(links) == len(set(links)) == 25
    assert links[:2] == [
        "https://github.com/quillfern-labs/tidepool-sync",
        "https://github.com/amberloom/Loomscript",
    ]
    assert links[-1] == "https://github.com/rookery-works/nestbox"
    assert answer.result.entries[0].title.untrusted_str() == "quillfern-labs/tidepool-sync"
    assert pages.fetched == [TRENDING]


async def test_a_page_the_reader_does_not_match_is_unparseable() -> None:
    answer = await fetch(RecordedPages({TRENDING: "github_readme.html"}), listing())
    assert answer == FetchFailed(error=Unparseable())


def test_a_row_without_its_link_is_still_an_entry() -> None:
    rows = b'<article class="Box-row"><h2>?</h2></article><article class="Box-row"><h2><a href="/a/b">a / b</a></h2>'
    parsed = GitHubTrendingListing().parse(Page(final_url=Url(TRENDING), content_type="text/html", body=rows))
    assert isinstance(parsed, Ok)
    assert [entry.link for entry in parsed.value] == [None, "https://github.com/a/b"]


async def test_a_readme_is_read_from_the_public_repository_page() -> None:
    pages = RecordedPages({REPO: "github_readme.html"})
    answer = await fetch(pages, readme())
    assert isinstance(answer, FetchOk)
    assert isinstance(answer.result, PageResult)
    page = answer.result
    assert (page.kind, page.final_url, page.readable) == ("readme", REPO, True)
    title = "sable-otter/otterlint: Finds dead feature flags & the code behind them"
    assert page.title.untrusted_str() == title
    assert check_line(page.title) == Ok(cast("CheckedLine", title))
    text = page.text.untrusted_str()
    assert text.startswith("otterlint\notterlint finds feature flags")
    assert "otterlint check ." in text
    assert "Works on Go & Python" in text
    assert "Navigation Menu" not in text
    assert "Folders and files" not in text
    assert pages.fetched == [REPO]


async def test_what_a_page_refuses_is_told_with_its_text() -> None:
    pages = RecordedPages({REPO: "github_readme.html"}, robots=("noindex, nosnippet",))
    answer = await fetch(pages, readme())
    assert isinstance(answer, FetchOk)
    assert isinstance(answer.result, PageResult)
    assert (answer.result.readable, answer.result.refuses) == (True, ("summary",))


async def test_a_plain_text_readme_is_read_as_written() -> None:
    answer = await fetch(RecordedPages({REPO: "github_readme_plain.html"}), readme())
    assert isinstance(answer, FetchOk)
    assert isinstance(answer.result, PageResult)
    assert answer.result.text.untrusted_str() == "MOSSDB\n\nA key-value store in one C file.\n\n      cc -O2 mossdb.c"


async def test_a_repository_without_a_readme_is_unreadable_but_named() -> None:
    answer = await fetch(RecordedPages({REPO: "github_no_readme.html"}), readme())
    assert isinstance(answer, FetchOk)
    assert isinstance(answer.result, PageResult)
    assert (answer.result.text.untrusted_str(), answer.result.readable) == ("", False)
    assert answer.result.title.untrusted_str() == "opalridge/ridgeline"
    assert answer.result.image == "https://opengraph.githubassets.com/5c0ffee/opalridge/ridgeline"


async def test_a_page_that_is_no_repository_is_unparseable() -> None:
    answer = await fetch(RecordedPages({REPO: "github_trending.html"}), readme())
    assert answer == FetchFailed(error=Unparseable())


async def test_a_repository_name_cannot_leave_its_place_in_the_address() -> None:
    pages = RecordedPages({})
    await fetch(pages, readme(name="x/../../y?z#w"))
    assert pages.fetched == ["https://github.com/sable-otter/x%2F..%2F..%2Fy%3Fz%23w"]


def count(kind: str, result: str) -> float:
    return REGISTRY.get_sample_value("fetcher_fetches_total", {"kind": kind, "result": result}) or 0


async def test_fetches_are_counted_by_kind_and_result() -> None:
    before = count("readme", "ok"), count("readme", "timeout")
    pages = RecordedPages({REPO: "github_readme.html"})
    await fetch(pages, readme())
    assert await fetch(pages, readme(name="gone")) == FetchFailed(error=FetchTimeout())
    assert (count("readme", "ok"), count("readme", "timeout")) == (before[0] + 1, before[1] + 1)


def test_a_missing_list_page_reader_is_refused_at_construction() -> None:
    with pytest.raises(ValueError, match="github-trending"):
        use_case(RecordedPages({}), listings={})


async def test_the_app_serves_its_routes_and_no_event_route() -> None:
    app = create_app(FetcherSettings(user_agent="a-test"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fetcher") as client:
        assert (await client.get("/healthz")).status_code == 200
        assert "fetcher_fetches_total" in (await client.get("/metrics")).text
        assert (await client.post("/v1/events")).status_code == 404
    assert (await post(app, {"kind": "listing", "url": TRENDING, "extractor": "unknown"})).status_code == 422


# --- Hostile pages


@pytest.mark.parametrize("href", ["//[x", "//a\uff0fb/c"])
async def test_a_link_that_is_no_address_costs_its_own_row_only(href: str) -> None:
    row = '<article class="Box-row"><h2><a href="{}">a / b</a></h2></article>'
    page = Page(
        final_url=Url(TRENDING), content_type="text/html", body=(row.format(href) + row.format("/a/b")).encode()
    )
    parsed = GitHubTrendingListing().parse(page)
    assert isinstance(parsed, Ok)
    assert [entry.link for entry in parsed.value] == [None, "https://github.com/a/b"]


class BrokenClient:
    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        raise LookupError("a private address: https://example.com/?key=hush-hush")


class Serving:
    def __init__(self, body: bytes) -> None:
        self.body = body

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        return Ok(Page(final_url=url, content_type="text/html", body=self.body))


async def test_what_a_site_makes_the_fetcher_raise_is_an_outcome(caplog: pytest.LogCaptureFixture) -> None:
    app = FastAPI()
    install(app, use_case(BrokenClient()))
    answer = await post(app, readme())
    assert (answer.status_code, RESPONSE.validate_json(answer.content)) == (200, FetchFailed(error=Unparseable()))
    assert "a readme fetch broke: LookupError at " in caplog.text
    assert "hush-hush" not in caplog.text


class Waiting:
    """Sites that answer when the test lets them."""

    def __init__(self) -> None:
        self.asked = 0
        self.answer = asyncio.Event()

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        self.asked += 1
        await self.answer.wait()
        return Err(FetchTimeout())


async def test_a_request_too_many_is_refused_before_its_site_is_asked() -> None:
    sites, app = Waiting(), FastAPI()
    install(app, use_case(sites, at_once=2))
    before = count("readme", "unavailable")
    held = [asyncio.create_task(post(app, readme())) for _ in range(2)]
    while sites.asked < 2:  # noqa: ASYNC110 - both get as far as their site
        await asyncio.sleep(0)
    assert (await post(app, readme())).status_code == 503
    assert (sites.asked, count("readme", "unavailable")) == (2, before + 1)
    sites.answer.set()
    assert [(await each).status_code for each in held] == [200, 200]
    assert (await post(app, readme())).status_code == 200, "a request that is done gives its place back"


TITLE: Final = b'<meta property="og:title" content="GitHub - a/b">'
SLOW: Final = TITLE + b'<article class="markdown-body">' + b"<div>" * 900_000
"""Nested this deep, its text alone takes minutes to read."""


def given_up(why: str) -> float:
    return REGISTRY.get_sample_value("fetcher_pages_given_up_total", {"why": why}) or 0


async def test_pages_made_to_take_long_are_given_up_and_hold_up_nothing() -> None:
    """More of them than are read at a time: what else the app does goes on meanwhile, name lookups in the loop's own
    threads included, and a good page gets its turn."""
    limit = 1.0
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(1))
    isolation = apart(seconds=limit)
    await isolation.start()
    page = Page(final_url=Url(REPO), content_type="text/html", body=SLOW)
    before = given_up("too-long")
    app = FastAPI()
    app.include_router(observability_router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fetcher") as client:
        reading = [asyncio.create_task(isolation.run(GitHubReadme().extract, page, PageText)) for _ in range(3)]
        good = asyncio.create_task(isolation.run(GitHubReadme().extract, replace(page, body=TITLE), PageText))
        slowest = 0.0
        while not all(task.done() for task in reading):
            asked = loop.time()
            await loop.getaddrinfo("127.0.0.1", 80)
            assert (await client.get("/healthz")).status_code == 200
            await asyncio.sleep(0.01)
            slowest = max(slowest, loop.time() - asked)
    assert [await task for task in reading] == [Err(Unparseable())] * 3
    assert given_up("too-long") == before + 3
    assert slowest < limit, "a round that waited for a page took at least the page's whole time"
    assert isinstance(await good, Ok)


async def test_a_small_page_with_a_huge_answer_is_given_up() -> None:
    """Every row holds all the rows after it, so each repeats the one long link."""
    link = "/a/" + "b" * 100_000
    body = '<article class="Box-row">' * 100 + f'<h2><a href="{link}">a / b</a></h2>'
    app = FastAPI()
    install(app, use_case(Serving(body.encode())))
    before = given_up("too-much")
    answer = await post(app, listing())
    assert (answer.status_code, RESPONSE.validate_json(answer.content)) == (200, FetchFailed(error=Unparseable()))
    assert given_up("too-much") == before + 1


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux holds a process to its memory limit")
async def test_a_small_page_made_to_fill_the_memory_is_given_up() -> None:
    """Every paragraph reopens every ``<b>`` before it."""
    body = TITLE + b"<p>" + b"".join(b"<b id=%d>" % number for number in range(2_000)) + b"<p>x" * 4_000
    assert len(body) < 64 * 1024
    before = given_up("raised") + given_up("died")
    page = Page(final_url=Url(REPO), content_type="text/html", body=body)
    assert await apart().run(GitHubReadme().extract, page, PageText) == Err(Unparseable())
    assert given_up("raised") + given_up("died") == before + 1


READERS: Final = """
import gc
import logging
import os
import pickle
import time
from multiprocessing.connection import Connection
from primitives.result import Ok

def reads(page):
    return Ok(f"{page.body.decode()} in another process: {os.getpid() != int(page.content_type)}")

def logs(page):
    logging.getLogger("a.library").error("cannot read %s", page.body.decode())
    return Ok("")

def writes_who_it_is_and_never_ends(page):
    open(page.body.decode(), "w").write(str(os.getpid()))
    while True:
        pass

def answers_nothing(page):
    pass

def dies(page):
    os._exit(1)

def raises(page):
    raise RecursionError(page.body.decode())

# What a parser's bug could let a page's author run.

def says(page):
    answering = next(each for each in gc.get_objects() if isinstance(each, Connection) and each.writable)
    os.write(answering.fileno(), page.body)
    return answering

def stops_halfway(page):
    says(page)
    time.sleep(60)

def never_stops(page):
    while True:
        says(page)

class Planted:
    def __reduce__(self):
        return exec, ("import os; os.environ['PLANTED'] = 'ran'",)

def plants(page):
    answering = says(page)
    answering.send(Planted())
    os._exit(0)

def leaves_one_behind(page):
    if os.fork() == 0:
        os.setsid()
        time.sleep(60)
"""


@pytest.fixture
def readers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    (tmp_path / "some_readers.py").write_text(READERS)
    monkeypatch.syspath_prepend(tmp_path)  # the other process imports a reader by its name
    yield importlib.import_module("some_readers")
    del sys.modules["some_readers"]


def a_page(body: bytes) -> Page:
    return Page(final_url=Url(REPO), content_type=str(os.getpid()), body=body)


async def test_a_reader_that_dies_or_raises_is_an_outcome(
    readers: ModuleType, caplog: pytest.LogCaptureFixture
) -> None:
    page = a_page(b"outside text")
    before = given_up("died"), given_up("raised")
    assert await apart().run(readers.reads, page, str) == Ok("outside text in another process: True")
    assert await apart().run(readers.dies, page, str) == Err(Unparseable())
    assert await apart().run(readers.raises, page, str) == Err(Unparseable())
    assert await apart().run(readers.answers_nothing, page, str) == Err(Unparseable())
    assert (given_up("died"), given_up("raised")) == (before[0] + 1, before[1] + 2)
    assert "RecursionError at " in caplog.text
    assert "outside text" not in caplog.text


async def test_what_a_parsers_library_logs_is_not_kept(readers: ModuleType, capfd: pytest.CaptureFixture[str]) -> None:
    assert await apart().run(readers.logs, a_page(b"outside text"), str) == Ok("")
    assert "outside text" not in "".join(capfd.readouterr())


async def test_one_page_starting_while_another_ends_costs_neither(
    readers: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both read the pipes on which the readers' ids and exit statuses come, and a slow read shows every mix-up: a good
    page given up, or this very process killed by an id that was another's exit status."""
    read_signed: Callable[[int], int] = forkserver.read_signed

    def slowly(pipe: int) -> int:
        time.sleep(0.002)
        return read_signed(pipe)

    monkeypatch.setattr(forkserver, "read_signed", slowly)
    pages = apart(at_once=8)
    read = await asyncio.gather(*(pages.run(readers.reads, a_page(b"a page"), str) for _ in range(100)))
    assert read == [Ok("a page in another process: True")] * 100


async def test_a_reader_whose_starter_was_killed_ends_by_itself(readers: ModuleType, tmp_path: Path) -> None:
    """It would run on for good, and the app could not stop while it does."""
    told = tmp_path / "reader"
    pages = apart(seconds=1)
    reading = asyncio.create_task(pages.run(readers.writes_who_it_is_and_never_ends, a_page(str(told).encode()), str))
    async with asyncio.timeout(20):
        while not (told.exists() and told.read_text()):  # noqa: ASYNC110 - no event for it
            await asyncio.sleep(0.01)
        starter = forkserver._forkserver._forkserver_pid  # type: ignore[attr-defined]
        os.kill(starter, signal.SIGKILL)
        while True:
            try:
                another = await pages.run(readers.reads, a_page(b"another"), str)
                break
            except Unavailable:  # the starter is not quite gone; a caller asks again too
                await asyncio.sleep(0.01)
        assert another == Ok("another in another process: True")
        assert await reading == Err(Unparseable())
        while _runs(int(told.read_text())):  # noqa: ASYNC110 - another process, not ours to wait for
            await asyncio.sleep(0.05)


def _runs(process: int) -> bool:
    """Whether it still does anything: one that ended may stay listed (``Z``) where nobody collects it."""
    asked = subprocess.run(["ps", "-o", "stat=", "-p", str(process)], capture_output=True, text=True, check=False)  # noqa: S603, S607
    return asked.stdout.strip()[:1] not in {"", "Z"}


@pytest.mark.parametrize(
    ("name", "body", "why"),
    [
        ("stops_halfway", b'+"half', "too-long"),
        ("never_stops", b"+" * 100_000, "too-much"),
        ("plants", b"", "died"),
        ("plants", b"+", "died"),
        pytest.param(
            *("leaves_one_behind", b"", "raised"),
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="nothing keeps root from starting a process"),
        ),
    ],
)
async def test_a_reader_taken_over_by_its_page_gets_no_further(
    readers: ModuleType, name: str, body: bytes, why: str
) -> None:
    before = given_up(why)
    async with asyncio.timeout(20):
        assert await apart(seconds=2).run(getattr(readers, name), a_page(body), str) == Err(Unparseable())
    assert given_up(why) == before + 1
    assert "PLANTED" not in os.environ


async def test_a_machine_that_can_start_no_process_costs_no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """The caller is told to ask again; an app that starts there stops."""

    def refuse(*, duplex: bool) -> None:
        raise OSError("too many open files")

    monkeypatch.setattr(isolation._PROCESSES, "Pipe", refuse)
    app = FastAPI()
    install(app, use_case(RecordedPages({REPO: "github_readme.html"})))
    before = count("readme", "unavailable"), count("readme", "unparseable")
    assert (await post(app, readme())).status_code == 503
    assert (count("readme", "unavailable"), count("readme", "unparseable")) == (before[0] + 1, before[1])
    with pytest.raises(Unavailable), TestClient(create_app(FetcherSettings(user_agent="a-test"))):
        pass
