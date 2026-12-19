"""``fetch``: one request, one outside fetch, one parse."""

from collections.abc import Mapping
from typing import Final, Literal, assert_never, get_args
from urllib.parse import quote

from contracts.ids import ExtractorName, Url
from contracts.internal.fetch import (
    ArticleRequest,
    EntriesResult,
    Entry,
    FeedRequest,
    FetchError,
    FetchRequest,
    FetchResult,
    ListingRequest,
    PageResult,
    ReadmeRequest,
)
from fetcher.ports import EntriesParser, Isolation, PageClient, PageText, TextExtractor
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

_FEED: Final = "application/atom+xml, application/rss+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.1"
_HTML: Final = "text/html, application/xhtml+xml;q=0.9, */*;q=0.1"


class FetchUseCase:
    def __init__(
        self,
        *,
        client: PageClient,
        feeds: EntriesParser,
        listings: Mapping[ExtractorName, EntriesParser],
        articles: TextExtractor,
        readmes: TextExtractor,
        isolation: Isolation,
        at_once: int,
    ) -> None:
        """``listings`` must cover every ``ExtractorName`` (refused at construction otherwise). ``at_once``: the
        requests that may be in hand, each with a page of its own in memory while it waits to be read."""
        missing = set(get_args(ExtractorName.__value__)) - set(listings)
        if missing:
            raise ValueError(f"no list-page reader for {', '.join(sorted(missing))}")
        self._client = client
        self._feeds = feeds
        self._listings = listings
        self._articles = articles
        self._readmes = readmes
        self._isolation = isolation
        self._at_once = at_once
        self._in_hand = 0

    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        """``readme`` reads ``https://github.com/<owner>/<name>``. One request too many raises
        ``primitives.errors.Unavailable`` before its site is asked, so that asking again costs the site nothing."""
        if self._in_hand >= self._at_once:
            raise Unavailable("place for another request")
        self._in_hand += 1
        try:
            return await self._fetch(request)
        finally:
            self._in_hand -= 1

    async def _fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        match request:
            case FeedRequest(url=url):
                return await self._entries("feed", url, _FEED, self._feeds)
            case ListingRequest(url=url, extractor=extractor):
                return await self._entries("listing", url, _HTML, self._listings[extractor])
            case ArticleRequest(url=url):
                return await self._page("article", url, self._articles)
            case ReadmeRequest(repo=repo):
                url = Url(f"https://github.com/{quote(repo.owner, safe='')}/{quote(repo.name, safe='')}")
                return await self._page("readme", url, self._readmes)
            case _:
                assert_never(request)

    async def _entries(
        self, kind: Literal["feed", "listing"], url: Url, accept: str, parser: EntriesParser
    ) -> Result[FetchResult, FetchError]:
        match await self._client.get(url, accept=accept):
            case Err() as refused:
                return refused
            case Ok(value=page):
                match await self._isolation.run(parser.parse, page, tuple[Entry, ...]):
                    case Err(error=error):
                        return Err(error)
                    case Ok(value=entries):
                        return Ok(EntriesResult(kind=kind, final_url=page.final_url, entries=entries))

    async def _page(
        self, kind: Literal["article", "readme"], url: Url, extractor: TextExtractor
    ) -> Result[FetchResult, FetchError]:
        match await self._client.get(url, accept=_HTML):
            case Err() as refused:
                return refused
            case Ok(value=page):
                match await self._isolation.run(extractor.extract, page, PageText):
                    case Err(error=error):
                        return Err(error)
                    case Ok(value=found):
                        return Ok(
                            PageResult(
                                kind=kind,
                                final_url=page.final_url,
                                title=found.title,
                                text=found.text,
                                readable=found.readable,
                                image=found.image,
                                refuses=found.refuses,
                            )
                        )
