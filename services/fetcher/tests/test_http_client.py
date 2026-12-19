"""The limits of one fetch, against a real server on this machine."""

import asyncio
import gzip
import tracemalloc
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import pytest

from contracts.ids import Url
from contracts.internal.fetch import (
    ArticleRequest,
    FetchError,
    FetchTimeout,
    HttpStatus,
    PageResult,
    RateLimited,
    TooLarge,
    Unparseable,
)
from fetcher.adapters.http_client import HttpPageClient
from fetcher.adapters.isolation import SeparateProcess
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.app.fetch import FetchUseCase
from fetcher.domain.limits import FetchLimits
from fetcher.ports import Page
from primitives.result import Err, Ok, Result

pytestmark = pytest.mark.anyio

LIMITS = FetchLimits(max_bytes=1000, timeout_seconds=0.5, max_redirects=2)

type Answer = Callable[[asyncio.StreamWriter], Awaitable[None]]


@dataclass
class Site:
    """Answers each path with what the test gives it; keeps the requests it got."""

    answers: dict[str, Answer]
    url: str = ""
    requests: list[str] = field(default_factory=list)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = (await reader.readuntil(b"\r\n\r\n")).decode()
        self.requests.append(request)
        try:
            await self.answers[request.split()[1]](writer)
            await writer.drain()
        except ConnectionError:
            pass  # the client has seen enough
        finally:
            writer.close()


@asynccontextmanager
async def serving(**answers: Answer) -> AsyncIterator[Site]:
    site = Site({f"/{path}": answer for path, answer in answers.items()})
    async with await asyncio.start_server(site.serve, "127.0.0.1", 0) as server:
        host, port = server.sockets[0].getsockname()
        site.url = f"http://{host}:{port}"
        yield site


def answer(status: str = "200 OK", body: bytes = b"", **headers: str) -> Answer:
    async def write(writer: asyncio.StreamWriter) -> None:
        lines = [f"HTTP/1.1 {status}", *(f"{name.replace('_', '-')}: {value}" for name, value in headers.items())]
        writer.write("\r\n".join([*lines, f"content-length: {len(body)}", "", ""]).encode() + body)

    return write


async def get(url: str, limits: FetchLimits = LIMITS) -> Result[Page, FetchError]:
    client = HttpPageClient(limits=limits, user_agent="a-test (+https://example.com)")
    try:
        return await client.get(Url(url), accept="text/html")
    finally:
        await client.aclose()


async def test_a_page_comes_with_its_final_address_and_type() -> None:
    async with serving(
        old=answer("301 Moved Permanently", location="/new"),
        new=answer(body=b"<p>hello", content_type="text/html; charset=utf-8"),
    ) as site:
        assert await get(f"{site.url}/old") == Ok(
            Page(final_url=Url(f"{site.url}/new"), content_type="text/html; charset=utf-8", body=b"<p>hello")
        )


def with_headers(body: bytes, *headers: tuple[str, str]) -> Answer:
    """A page sent with ``headers``, a name given more than once included."""

    async def write(writer: asyncio.StreamWriter) -> None:
        lines = ["HTTP/1.1 200 OK", *(f"{name}: {value}" for name, value in headers)]
        writer.write("\r\n".join([*lines, f"content-length: {len(body)}", "", ""]).encode() + body)

    return write


async def test_a_page_comes_with_every_preview_directive_its_response_gave() -> None:
    sent = with_headers(
        b"<p>hello",
        ("X-Robots-Tag", "noindex"),
        ("x-robots-tag", "googlebot: nosnippet"),
        ("TDM-Reservation", "1"),
    )
    async with serving(page=sent) as site:
        got = await get(f"{site.url}/page")
    assert isinstance(got, Ok)
    assert (got.value.robots, got.value.tdm_reservation) == (("noindex", "googlebot: nosnippet"), ("1",))


async def test_a_refusal_sent_only_as_a_header_reaches_the_answer() -> None:
    article = (Path(__file__).parent / "fixtures" / "article.html").read_bytes()
    limits = FetchLimits(parse_seconds=20)
    client = HttpPageClient(limits=limits, user_agent="a-test (+https://example.com)")
    isolation = SeparateProcess(limits=limits, at_once=1)
    fetcher = FetchUseCase(
        client=client,
        feeds=FeedparserFeeds(),
        listings={"github-trending": GitHubTrendingListing()},
        articles=TrafilaturaArticles(),
        readmes=GitHubReadme(),
        isolation=isolation,
        at_once=1,
    )
    sent = with_headers(article, ("content-type", "text/html; charset=utf-8"), ("x-robots-tag", "nosnippet"))
    try:
        async with serving(article=sent) as site:
            got = await fetcher.fetch(ArticleRequest(url=Url(f"{site.url}/article")))
    finally:
        await client.aclose()
        isolation.close()
    assert isinstance(got, Ok)
    assert isinstance(got.value, PageResult)
    assert (got.value.readable, got.value.refuses) == (True, ("summary",))


async def test_no_cookie_or_credential_is_ever_sent() -> None:
    async with serving(
        first=answer("302 Found", location="/second", set_cookie="session=abc; Path=/"), second=answer()
    ) as site:
        await get(f"{site.url.replace('//', '//user:word@')}/first")
    assert len(site.requests) == 2
    for request in site.requests:
        names = {line.partition(":")[0].lower() for line in request.splitlines()[1:]}
        assert not names & {"cookie", "authorization", "proxy-authorization"}
        assert "accept: text/html" in request.lower()
        assert "user-agent: a-test (+https://example.com)" in request.lower()


async def test_redirects_stop_at_the_limit() -> None:
    async with serving(
        a=answer("302 Found", location="/b"),
        b=answer("302 Found", location="/c"),
        c=answer("307 Temporary Redirect", location="/d"),
        d=answer(body=b"x"),
    ) as site:
        assert isinstance(await get(f"{site.url}/b"), Ok)
        site.requests.clear()
        assert await get(f"{site.url}/a") == Err(HttpStatus(status=307))
        assert len(site.requests) == 3


async def test_a_page_at_the_cap_is_read_and_one_byte_more_is_not() -> None:
    async with serving(at=answer(body=b"x" * 1000), over=answer(body=b"x" * 1001)) as site:
        assert isinstance(await get(f"{site.url}/at"), Ok)
        assert await get(f"{site.url}/over") == Err(TooLarge(limit_bytes=1000))


async def test_the_cap_counts_what_a_compressed_page_unpacks_to() -> None:
    packed = gzip.compress(b"x" * 100_000)
    assert len(packed) < 1000
    async with serving(bomb=answer(body=packed, content_encoding="gzip")) as site:
        assert await get(f"{site.url}/bomb") == Err(TooLarge(limit_bytes=1000))


async def test_a_compressed_page_is_read_whole() -> None:
    page = bytes(range(256)) * 3
    async with serving(
        packed=answer(body=gzip.compress(page), content_encoding="gzip"),
        plain=answer(body=page, content_encoding="identity"),
    ) as site:
        for path in ("packed", "plain"):
            read = await get(f"{site.url}/{path}")
            assert isinstance(read, Ok)
            assert read.value.body == page
    assert all("accept-encoding: gzip\r\n" in request.lower() for request in site.requests)


@pytest.mark.parametrize("layers", [1, 2])
async def test_a_page_made_to_fill_the_memory_is_not_unpacked(layers: int) -> None:
    packed, encoding = bytes(200 * 1024 * 1024), ", ".join(["gzip"] * layers)
    for _ in range(layers):
        packed = gzip.compress(packed)
    async with serving(bomb=answer(body=packed, content_encoding=encoding)) as site:
        tracemalloc.start()
        try:
            assert isinstance(await get(f"{site.url}/bomb"), Err)
            assert tracemalloc.get_traced_memory()[1] < 5 * 1024 * 1024
        finally:
            tracemalloc.stop()


ENDLESS: Final = {
    "plain": (b"", b"x" * 100, TooLarge(limit_bytes=1000)),
    "after the end of a compressed page": (gzip.compress(b"hi"), b"\0" * 100, Unparseable()),
    # Empty blocks, which unpack to nothing and end nothing.
    "that unpacks to nothing": (gzip.compress(b"")[:10], b"\0\0\0\xff\xff" * 20, TooLarge(limit_bytes=1000)),
}


@pytest.mark.parametrize("case", ENDLESS)
async def test_an_endless_page_is_cut_off(case: str) -> None:
    start, more, refusal = ENDLESS[case]
    packing = b"content-encoding: gzip\r\n" if start else b""

    async def endless(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\n" + packing + b"\r\n" + start)
        while True:
            writer.write(more)
            await writer.drain()

    async with serving(endless=endless) as site:
        assert await get(f"{site.url}/endless") == Err(refusal)


async def test_the_time_limit_holds_for_the_whole_fetch() -> None:
    """Each byte comes well inside the limit; the page never ends."""

    async def dripping(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        while True:
            writer.write(b"x")
            await writer.drain()
            await asyncio.sleep(0.02)

    async with serving(slow=dripping) as site:
        assert await get(f"{site.url}/slow") == Err(FetchTimeout())


@pytest.mark.parametrize(
    ("given", "refusal"),
    [
        (answer("404 Not Found"), HttpStatus(status=404)),
        (answer("500 Internal Server Error"), HttpStatus(status=500)),
        (answer("302 Found"), HttpStatus(status=302)),
        (answer("302 Found", location="ftp://example.com/x"), Unparseable()),
        (answer("429 Too Many Requests", retry_after="60"), RateLimited(retry_after_seconds=60)),
        (answer("429 Too Many Requests", retry_after="Fri, 02 Jan 2026 03:04:05 GMT"), RateLimited()),
        (answer("429 Too Many Requests"), RateLimited()),
        (answer("429 Too Many Requests", retry_after="9" * 5000), RateLimited()),
        (answer("302 Found", location="http://xn--a.com/"), Unparseable()),
        (answer("302 Found", location="http://127.0.0.1:99999/"), Unparseable()),
        (answer("302 Found", location="http://[x/"), FetchTimeout()),
        (answer(body=b"not gzip", content_encoding="gzip"), Unparseable()),
        (answer(body=gzip.compress(gzip.compress(b"x")), content_encoding="gzip, gzip"), Unparseable()),
        (answer(body=b"x", content_encoding="br"), Unparseable()),
        (answer(body=gzip.compress(b"half a page")[:-9], content_encoding="gzip"), Unparseable()),
        (
            answer(body=gzip.compress(b"a page") + gzip.compress(b" and its end"), content_encoding="gzip"),
            Unparseable(),
        ),
    ],
)
async def test_a_refusal_keeps_its_kind(given: Answer, refusal: FetchError) -> None:
    async with serving(page=given) as site:
        assert await get(f"{site.url}/page") == Err(refusal)


async def test_a_site_that_gives_no_answer_is_an_outcome_not_a_crash() -> None:
    async def hang_up(writer: asyncio.StreamWriter) -> None:
        writer.close()

    async with serving(page=hang_up) as site:
        assert await get(f"{site.url}/page") == Err(FetchTimeout())
    assert await get(f"{site.url}/page") == Err(FetchTimeout())  # nothing listens there any more
