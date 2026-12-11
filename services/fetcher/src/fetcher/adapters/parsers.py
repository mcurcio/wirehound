"""Every parser of outside markup lives here, in the one service that holds no credentials."""

import calendar
import io
import warnings
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Any, Final, cast
from urllib.parse import urljoin, urlsplit

import feedparser
from selectolax.lexbor import LexborHTMLParser

from checked_line.untrusted import UntrustedText
from contracts.internal.fetch import Entry, Unparseable
from fetcher.ports import Page, PageText
from primitives.result import Err, Ok, Result

with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # it asks for a library to reach a proxy with; nothing here lets it fetch
    from trafilatura import bare_extraction
    from trafilatura.settings import Document


def _document(page: Page) -> LexborHTMLParser:
    """For GitHub's pages, which are UTF-8."""
    return LexborHTMLParser(page.body.decode("utf-8", errors="replace"))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _absolute(page_url: str, href: str) -> str | None:
    """``None`` for a link that is no address at all (``//[x``): it costs its own entry, not the page."""
    try:
        link = urljoin(page_url, href)
        urlsplit(link)  # which an empty ``page_url`` leaves to whoever reads the link next
        return link
    except ValueError:
        return None


_MARKUP: Final = frozenset({"text/html", "application/xhtml+xml"})

_APART: Final = (
    "address, article, aside, blockquote, br, dd, div, dl, dt, figcaption, figure, footer, h1, h2, h3, h4, h5, h6, "
    "header, hr, li, ol, p, pre, section, table, td, th, tr, ul"
)
"""Elements a reader sees apart from what is beside them, so their words are not run together."""

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


class FeedparserFeeds:
    """RSS and Atom via feedparser, one entry per item in the feed's order. A page that is neither is
    ``Unparseable``; a feed with no entry is a good read of nothing."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        feed = feedparser.parse(
            io.BytesIO(page.body),  # bytes alone are tried as a file's name first
            response_headers={"content-type": page.content_type, "content-location": page.final_url},
            # What is taken from the markup is words and one link, read below.
            sanitize_html=False,
            resolve_relative_uris=False,
        )
        if not feed.get("version"):
            return Err(Unparseable())
        host = _host_of(page.final_url)
        return Ok(tuple(_entry(given, host) for given in feed.entries))


def _entry(given: Mapping[str, Any], host: str) -> Entry:
    title = given.get("title_detail", {"value": ""})
    contents = given.get("content", [])
    excerpt = _plain(given["summary_detail"] if "summary_detail" in given else next(iter(contents), {"value": ""}))
    return Entry(
        link=given.get("link") or None,
        headline_link=_link_away([*contents, given.get("summary_detail", {"value": ""})], host),
        title=UntrustedText(_plain(title)),
        excerpt=UntrustedText(excerpt) if excerpt else None,
        published_at=_instant(given.get("published_parsed") or _updated(given)),
    )


def _plain(written: Mapping[str, Any]) -> str:
    """One line of plain text: markup read as a browser reads it, which decodes its entities once. What a feed says is
    text, or feedparser takes for it, is left as it is: ``Vec<T>`` is no element there."""
    if written.get("type") not in _MARKUP:
        return _one_line(written["value"])
    document = LexborHTMLParser(written["value"])
    document.strip_tags(["script", "style"])
    for element in document.css(_APART):
        element.insert_before(" ")
        element.insert_after(" ")
    return "" if document.body is None else _one_line(document.body.text())


def _link_away(texts: list[Mapping[str, Any]], host: str) -> str | None:
    """The first link in an entry's texts to a web page on another host than the feed's."""
    for text in texts:
        if text.get("type") not in _MARKUP:
            continue
        for href in _links(text["value"]):
            link = _absolute(text.get("base") or "", href)
            if link is not None and _host_of(link) not in {"", host}:
                return link
    return None


def _links(markup: str) -> Iterator[str]:
    for element in LexborHTMLParser(markup).css("a[href]"):
        if href := element.attributes.get("href"):
            yield href.strip()


def _host_of(url: str) -> str:
    """Lower-case, ``www.`` stripped; empty for an address with none (``mailto:``)."""
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _updated(given: Mapping[str, Any]) -> tuple[int, ...] | None:
    """Asked for with ``in`` first: to a plain ``get`` feedparser answers with the date of publishing, and warns."""
    if "updated_parsed" not in given:
        return None
    return cast("tuple[int, ...] | None", given["updated_parsed"])


def _instant(parsed: tuple[int, ...] | None) -> datetime | None:
    """feedparser's UTC time; ``None`` for a date that cannot be."""
    if parsed is None:
        return None
    try:
        return _EPOCH + timedelta(seconds=calendar.timegm(parsed))
    except (ValueError, OverflowError):
        return None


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


_UNREADABLE: Final = PageText(title=UntrustedText(""), text=UntrustedText(""), readable=False)
"""Without the title the page gives: that is often its sign-in wall's."""


class TrafilaturaArticles:
    """An article's main text via trafilatura. Any page without one, whatever it is (a picture, a PDF), is read and not
    ``readable``: asking for it again would change nothing."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        found = bare_extraction(_written(page), include_comments=False, with_metadata=True)
        text = (found.text or "").strip() if isinstance(found, Document) else ""
        if not isinstance(found, Document) or not text:
            return Ok(_UNREADABLE)
        return Ok(PageText(title=UntrustedText(_one_line(found.title or "")), text=UntrustedText(text), readable=True))


def _written(page: Page) -> str | bytes:
    """The page in the charset it was sent with; as it came when that says none, or one unknown, for trafilatura to
    find out."""
    header = Message()
    header["content-type"] = page.content_type
    charset = header.get_content_charset()
    if charset is None:
        return page.body
    try:
        return page.body.decode(charset, errors="replace")
    except LookupError:
        return page.body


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
