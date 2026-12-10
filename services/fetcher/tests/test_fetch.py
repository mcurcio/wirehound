"""``POST /v1/fetch`` on recorded pages: GitHub's current markup, with invented repositories and text."""

import asyncio
import importlib
import os
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import TypeAdapter, ValidationError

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
from fetcher.adapters.isolation import SeparateProcess
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.adapters.routes import install
from fetcher.app.fetch import FetchUseCase
from fetcher.main import FetcherSettings, create_app
from fetcher.ports import EntriesParser, Page, PageClient
from observability.http import router as observability_router
from primitives.result import Err, Ok, Result

pytestmark = pytest.mark.anyio

FIXTURES: Final = Path(__file__).parent / "fixtures"
TRENDING: Final = "https://github.com/trending"
REPO: Final = "https://github.com/sable-otter/otterlint"
RESPONSE: Final[TypeAdapter[FetchOk | FetchFailed]] = TypeAdapter(FetchResponse)


class RecordedPages:
    """``PageClient`` over a fixture per address; any other address gives no answer."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.fetched: list[str] = []

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        self.fetched.append(url)
        if url not in self.pages:
            return Err(FetchTimeout())
        body = (FIXTURES / self.pages[url]).read_bytes()
        return Ok(Page(final_url=url, content_type="text/html; charset=utf-8", body=body))


def use_case(
    client: PageClient, listings: dict[ExtractorName, EntriesParser] | None = None, *, seconds: float = 20
) -> FetchUseCase:
    return FetchUseCase(
        client=client,
        feeds=FeedparserFeeds(),
        listings={"github-trending": GitHubTrendingListing()} if listings is None else listings,
        articles=TrafilaturaArticles(),
        readmes=GitHubReadme(),
        isolation=SeparateProcess(seconds=seconds),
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


async def test_a_page_that_is_no_repository_is_unparseable() -> None:
    answer = await fetch(RecordedPages({REPO: "github_trending.html"}), readme())
    assert answer == FetchFailed(error=Unparseable())


async def test_a_repository_name_cannot_leave_its_place_in_the_address() -> None:
    pages = RecordedPages({})
    await fetch(pages, readme(name="x/../../y?z#w"))
    assert pages.fetched == ["https://github.com/sable-otter/x%2F..%2F..%2Fy%3Fz%23w"]


async def test_fetches_are_counted_by_kind_and_result() -> None:
    def count(kind: str, result: str) -> float:
        return REGISTRY.get_sample_value("fetcher_fetches_total", {"kind": kind, "result": result}) or 0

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


@pytest.mark.parametrize("kind", ["feed", "article"])
async def test_a_kind_with_no_reader_yet_is_an_outcome(kind: str) -> None:
    app = FastAPI()
    install(app, use_case(Serving(b"<rss/>")))
    answer = await post(app, {"kind": kind, "url": "https://example.com/"})
    assert (answer.status_code, RESPONSE.validate_json(answer.content)) == (200, FetchFailed(error=Unparseable()))


async def test_a_page_made_to_take_long_is_given_up_and_holds_up_nothing() -> None:
    """Nested this deep, its text alone takes minutes to read."""
    title = b'<meta property="og:title" content="GitHub - a/b">'
    hostile = use_case(Serving(title + b'<article class="markdown-body">' + b"<div>" * 900_000), seconds=1)
    app = FastAPI()
    install(app, hostile)
    app.include_router(observability_router)
    clock = asyncio.get_running_loop().time
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fetcher") as client:
        fetching = asyncio.create_task(client.post("/v1/fetch", json=readme()))
        slowest = 0.0
        while not fetching.done():
            asked = clock()
            assert (await client.get("/healthz")).status_code == 200
            slowest = max(slowest, clock() - asked)
            await asyncio.sleep(0.01)
    assert RESPONSE.validate_json((await fetching).content) == FetchFailed(error=Unparseable())
    assert slowest < 0.5


READERS: Final = """
import os
from primitives.result import Ok

def reads(page):
    return Ok(f"{page.body.decode()} in another process: {os.getpid() != int(page.content_type)}")

def dies(page):
    os._exit(1)

def raises(page):
    raise RecursionError(page.body.decode())
"""


async def test_a_reader_that_dies_or_raises_is_an_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "some_readers.py").write_text(READERS)
    monkeypatch.syspath_prepend(tmp_path)  # the other process imports a reader by its name
    readers = importlib.import_module("some_readers")
    page = Page(final_url=Url(REPO), content_type=str(os.getpid()), body=b"outside text")
    isolation = SeparateProcess(seconds=20)
    assert await isolation.run(readers.reads, page) == Ok("outside text in another process: True")
    assert await isolation.run(readers.dies, page) == Err(Unparseable())
    assert await isolation.run(readers.raises, page) == Err(Unparseable())
    assert "RecursionError at " in caplog.text
    assert "outside text" not in caplog.text


def test_ranges_that_would_not_be_refused_stop_the_start() -> None:
    with pytest.raises(ValidationError, match="not supported in this version"):
        FetcherSettings(user_agent="a-test", refused_cidrs=("192.0.2.0/24",))
