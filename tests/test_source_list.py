"""What ``check-sources`` lets through, the Fetcher can read: the two live in services that do not know each other."""

from collections.abc import Callable
from itertools import product
from pathlib import Path
from typing import get_args

import pytest
import yaml

from checked_line.untrusted import UntrustedText
from contracts.ids import ExtractorName, SourceId, Url
from contracts.internal.events import ArticleTarget, ReadmeTarget
from contracts.internal.fetch import ArticleRequest, Entry, FetchError, FetchRequest, ReadmeRequest, Unparseable
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, GitHubTrendingListing, TrafilaturaArticles
from fetcher.app.fetch import FetchUseCase
from fetcher.ports import Page
from primitives.result import Ok, Result
from sourcing.adapters.source_file import SourceListError, load_source_list
from sourcing.domain.items import evidence_target, plan_sightings
from sourcing.domain.sources import LinkRule, SourceKind, fetch_of

pytestmark = pytest.mark.anyio

COMBINATIONS = list(
    product(get_args(SourceKind.__value__), [None, *get_args(ExtractorName.__value__)], get_args(LinkRule.__value__))
)


class AnyPage:
    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        return Ok(Page(final_url=url, content_type="text/html", body=b"<p>"))


class InPlace:
    """Lets a reader that is not written raise."""

    async def run[T](
        self, read: Callable[[Page], Result[T, Unparseable]], page: Page, answer: type[T]
    ) -> Result[T, Unparseable]:
        return read(page)


async def test_every_source_the_check_accepts_has_its_readers(tmp_path: Path) -> None:
    fetcher = FetchUseCase(
        client=AnyPage(),
        feeds=FeedparserFeeds(),
        listings={"github-trending": GitHubTrendingListing()},
        articles=TrafilaturaArticles(),
        readmes=GitHubReadme(),
        isolation=InPlace(),
        at_once=1,
    )
    accepted = 0
    for kind, extractor, link in COMBINATIONS:
        source = {"id": "a", "url": "https://example.com/", "kind": kind, "link": link, "every_minutes": 60}
        source |= {} if extractor is None else {"extractor": extractor}
        listed = tmp_path / "sources.yaml"
        listed.write_text(yaml.safe_dump({"sources": [source]}), encoding="utf-8")
        try:
            config = load_source_list(listed).get(SourceId("a"))
        except SourceListError:
            continue
        assert config is not None
        accepted += 1
        links = ("https://github.com/owner/name", "https://example.com/an-article")
        plan = plan_sightings(config, [Entry(link=each, title=UntrustedText("")) for each in links])
        requests: list[FetchRequest] = [fetch_of(config)]
        for item in plan.accepted:
            match evidence_target(config, item.link):
                case ArticleTarget(url=url):
                    requests.append(ArticleRequest(url=url))
                case ReadmeTarget(repo=repo):
                    requests.append(ReadmeRequest(repo=repo))
        assert len(requests) > 1
        for request in requests:
            await fetcher.fetch(request)
    assert accepted
