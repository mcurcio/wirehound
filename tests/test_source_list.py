"""What ``check-sources`` lets through, the Fetcher can read: the two live in services that do not know each other."""

from collections.abc import Callable
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import Final, get_args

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
from sourcing.domain.sources import LinkRule, SourceConfig, SourceKind, fetch_of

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
        links = ("https://github.com/owner/name", "https://example.org/an-article")
        found = [Entry(link=each, headline_link=each, title=UntrustedText("")) for each in links]
        plan = plan_sightings(config, found, read_from=config.url, now=datetime(2026, 1, 2, tzinfo=UTC))
        requests: list[FetchRequest] = [fetch_of(config)]
        for item in plan.accepted:
            match evidence_target(item.link):
                case ArticleTarget(url=url):
                    requests.append(ArticleRequest(url=url))
                case ReadmeTarget(repo=repo):
                    requests.append(ReadmeRequest(repo=repo))
        assert len(requests) > 1
        for request in requests:
            await fetcher.fetch(request)
    assert accepted


ROOT: Final = Path(__file__).parents[1]
LISTED: Final = [source for source in load_source_list(ROOT / "examples/sources.yaml").all() if source.kind == "feed"]


@pytest.mark.parametrize("source", LISTED, ids=lambda source: source.id)
def test_each_feed_of_the_example_list_becomes_items_from_its_recorded_page(source: SourceConfig) -> None:
    """A feed added to the list needs a recorded page."""
    name = "github_releases" if source.url.endswith("/releases.atom") else source.id.replace("-", "_")
    body = (ROOT / f"services/fetcher/tests/fixtures/feed_{name}.xml").read_bytes()
    parsed = FeedparserFeeds().parse(Page(final_url=source.url, content_type="application/xml", body=body))
    assert isinstance(parsed, Ok)
    now = datetime(2026, 1, 2, 12, tzinfo=UTC)
    accepted = plan_sightings(source, parsed.value, read_from=source.url, now=now).accepted
    assert accepted
    assert all(item.title.untrusted_str() and item.published_at for item in accepted)
