"""Every parser of outside markup lives here, in the one service that holds no credentials."""

from contracts.internal.fetch import Entry, Unparseable
from fetcher.ports import Page, PageText
from primitives.result import Result


class FeedparserFeeds:
    """RSS and Atom via feedparser."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        raise NotImplementedError


class GitHubTrendingListing:
    """``https://github.com/trending`` via selectolax: one entry per repository row, in page order."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        raise NotImplementedError


class TrafilaturaArticles:
    """An article's main text via trafilatura."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        raise NotImplementedError


class GitHubReadme:
    """A public repository page's rendered README via selectolax."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        raise NotImplementedError
