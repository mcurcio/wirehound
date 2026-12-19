"""Every parser of outside markup lives here, in the one service that holds no credentials."""

import calendar
import io
import re
import warnings
from collections.abc import Iterator, Mapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Any, Final, cast
from urllib.parse import urljoin, urlsplit

import feedparser
from feedparser.encodings import convert_to_utf8
from feedparser.mixin import _FeedParserMixin
from selectolax.lexbor import LexborHTMLParser, LexborNode

from checked_line.untrusted import UntrustedText
from contracts.internal.fetch import Entry, PreviewRefusal, Unparseable
from fetcher.domain.preview import refusals_of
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


_THE_FEED_ITSELF: Final = "the-feed-itself"
"""In place of the query of a feed's address, in what its entries' links are resolved against. A link to a page of its
own loses it, whatever it is; an empty one, or one to a place in the page (``#1``), keeps it and shows itself by it. The
query never gets near an entry: it can be a reader's token."""

_REFERENCES: Final = re.compile(r"(?:&#(?:[0-9]+|[xX][0-9a-fA-F]+);)+")
_NO_CHARACTER: Final = 0xFFFD


def _with_whole_characters(markup: str) -> str:
    """Without the numeric references to what is no character: feedparser raises on one, and the whole feed would be
    lost to it. Two that are the halves of one, as careless programs write an emoji (``&#55357;&#56832;``), become that
    one; any other becomes U+FFFD."""
    return _REFERENCES.sub(_whole, markup)


def _whole(references: re.Match[str]) -> str:
    units = [_code(reference) for reference in references[0][2:-1].split(";&#")]
    if not any(unit == _NO_CHARACTER or 0xD800 <= unit <= 0xDFFF for unit in units):
        return references[0]
    joined = "".join(map(chr, units)).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return "".join(f"&#{ord(character)};" for character in joined)


def _code(reference: str) -> int:
    digits, base = (reference[1:], 16) if reference[0] in "xX" else (reference, 10)
    digits = digits.lstrip("0")
    if len(digits) > len("1114111"):  # the highest there is; what is far longer, int() refuses to read
        return _NO_CHARACTER
    code = int(digits or "0", base)
    return code if code <= 0x10FFFF else _NO_CHARACTER


def _leave_out_what_breaks(parser: Any) -> None:
    """Have an element that feedparser's own code fails on cost that element, not the feed: several of its handlers
    raise on one that is not where they expect it (a ``gml:pos`` outside a ``georss:where``)."""
    start, end = parser.unknown_starttag, parser.unknown_endtag

    def unknown_starttag(self: Any, tag: str, attributes: Any) -> None:
        with suppress(LookupError, TypeError, ValueError):
            start(self, tag, attributes)

    def unknown_endtag(self: Any, tag: str) -> None:
        depth = self.depth
        try:
            end(self, tag)
        except (LookupError, TypeError, ValueError):
            if self.depth == depth:
                end(self, "left-out")  # nothing is called that: it only closes the element

    parser.unknown_starttag, parser.unknown_endtag = unknown_starttag, unknown_endtag


_leave_out_what_breaks(_FeedParserMixin)


class FeedparserFeeds:
    """RSS and Atom via feedparser, one entry per item in the feed's order. A page that is neither is
    ``Unparseable``; a feed with no entry is a good read of nothing."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]:
        written = convert_to_utf8({"content-type": page.content_type}, page.body, {}).decode("utf-8", errors="replace")
        feed = feedparser.parse(
            io.BytesIO(_with_whole_characters(written).encode()),  # bytes alone are tried as a file's name first
            response_headers={
                "content-type": "application/xml; charset=utf-8",
                "content-location": urlsplit(page.final_url)._replace(query=_THE_FEED_ITSELF, fragment="").geturl(),
            },
            # What is taken from the markup is words and one link, read below.
            sanitize_html=False,
            resolve_relative_uris=False,
        )
        if not feed.get("version"):
            return Err(Unparseable())
        host = _host_of(page.final_url)
        return Ok(tuple(_entry(given, host) for given in feed.entries))


def _entry(given: Mapping[str, Any], host: str) -> Entry:
    title, link = given.get("title_detail", {"value": ""}), given.get("link") or ""
    contents = given.get("content", [])
    excerpt = _plain(given["summary_detail"] if "summary_detail" in given else next(iter(contents), {"value": ""}))
    return Entry(
        link=None if link.partition("#")[0].endswith(f"?{_THE_FEED_ITSELF}") else link or None,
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
    document = LexborHTMLParser(_with_whole_characters(written["value"]))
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


class TrafilaturaArticles:
    """An article's main text via trafilatura. Any page without one, whatever it is (a picture, a PDF), is read and not
    ``readable``: asking for it again would change nothing. Such a page gives neither the title nor the picture it
    declares: those are often its sign-in wall's."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        written = _written(page)
        refuses = _refusals(page, LexborHTMLParser(written))
        found = bare_extraction(written, include_comments=False, with_metadata=True)
        text = (found.text or "").strip() if isinstance(found, Document) else ""
        if not isinstance(found, Document) or not text:
            return Ok(PageText(UntrustedText(""), UntrustedText(""), readable=False, image=None, refuses=refuses))
        return Ok(
            PageText(
                title=UntrustedText(_one_line(found.title or "")),
                text=UntrustedText(text),
                readable=True,
                image=_picture(page, found.image),
                refuses=refuses,
            )
        )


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
    ``<owner>/<name>: <description>``, without the site's name. A repository with no README has no readable text, and
    still its title and the picture GitHub declares for it: its own title says the page is the repository's. A page
    that is no repository's is ``Unparseable``."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]:
        document = _document(page)
        title = _one_line(_content(document.css_first('meta[property="og:title"]')) or "")
        if not title.startswith(_SITE):
            return Err(Unparseable())
        # A rendered README (Markdown and its kin), or a plain-text one.
        readme = document.css_first("article.markdown-body, div.plain > pre")
        text = "" if readme is None else readme.text().strip()
        return Ok(
            PageText(
                title=UntrustedText(title.removeprefix(_SITE)),
                text=UntrustedText(text),
                readable=bool(text),
                image=_picture(page, _content(document.css_first('meta[property="og:image"]'))),
                refuses=_refusals(page, document),
            )
        )


def _content(meta: LexborNode | None) -> str | None:
    return None if meta is None else meta.attributes.get("content")


def _picture(page: Page, declared: str | None) -> str | None:
    """The preview picture a page declares, absolute against its final address; ``None`` when it declares none."""
    declared = (declared or "").strip()
    return _absolute(page.final_url, declared) if declared else None


def _refusals(page: Page, document: LexborHTMLParser) -> tuple[PreviewRefusal, ...]:
    """What the page and its response ask not to be shown of it. Only the robots ``<meta>`` addressed to every crawler
    is read: one named for a crawler (``<meta name="googlebot">``) is that crawler's."""
    return refusals_of(
        [*page.robots, *_contents(document, "robots")],
        [*page.tdm_reservation, *_contents(document, "tdm-reservation")],
    )


def _contents(document: LexborHTMLParser, name: str) -> list[str]:
    return [content for meta in document.css(f'meta[name="{name}" i]') if (content := _content(meta)) is not None]
