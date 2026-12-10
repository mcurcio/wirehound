"""Every parser of outside markup lives here, in the one service that holds no credentials."""

from typing import Final
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from checked_line.untrusted import UntrustedText
from contracts.internal.fetch import Entry, Unparseable
from fetcher.ports import Page, PageText
from primitives.result import Err, Ok, Result


def _document(page: Page) -> LexborHTMLParser:
    """For GitHub's pages, which are UTF-8."""
    return LexborHTMLParser(page.body.decode("utf-8", errors="replace"))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _absolute(page_url: str, href: str) -> str | None:
    """``None`` for a link that is no address at all (``//[x``): it costs its own entry, not the page."""
    try:
        return urljoin(page_url, href)
    except ValueError:
        return None


class FeedparserFeeds:
    """RSS and Atom via feedparser."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        raise NotImplementedError


class GitHubTrendingListing:
    """``https://github.com/trending`` via selectolax: one entry per repository row, in page order. A page
    with no repository link in any row is one this reader no longer matches: ``Unparseable``."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        entries: list[Entry] = []
        for row in _document(page).css("article.Box-row"):
            heading = row.css_first("h2 a[href]")
            href = None if heading is None else heading.attributes.get("href")
            if heading is None or not href:
                entries.append(Entry(link=None, title=UntrustedText("")))
                continue
            # The heading reads "owner / name" over several lines.
            name = "".join(heading.text().split())
            entries.append(Entry(link=_absolute(page.final_url, href), title=UntrustedText(name)))
        if all(entry.link is None for entry in entries):
            return Err(Unparseable())
        return Ok(tuple(entries))


class TrafilaturaArticles:
    """An article's main text via trafilatura."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        raise NotImplementedError


_SITE: Final = "GitHub - "


class GitHubReadme:
    """A public repository page's rendered README via selectolax. The title is GitHub's own for the page,
    ``<owner>/<name>: <description>``, without the site's name. A repository with no README has no readable text; a
    page that is no repository's is ``Unparseable``."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        document = _document(page)
        named = document.css_first('meta[property="og:title"]')
        title = _one_line((None if named is None else named.attributes.get("content")) or "")
        if not title.startswith(_SITE):
            return Err(Unparseable())
        # A rendered README (Markdown and its kin), or a plain-text one.
        readme = document.css_first("article.markdown-body, div.plain > pre")
        text = "" if readme is None else readme.text().strip()
        return Ok(
            PageText(title=UntrustedText(title.removeprefix(_SITE)), text=UntrustedText(text), readable=bool(text))
        )
