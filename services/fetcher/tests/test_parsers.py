"""Feeds and articles on recorded pages: each site's current markup, with invented news."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest

from contracts.ids import Url
from contracts.internal.fetch import Entry, Unparseable
from fetcher.adapters.parsers import FeedparserFeeds, GitHubReadme, TrafilaturaArticles
from fetcher.ports import Page, PageText
from primitives.result import Err, Ok

FIXTURES: Final = Path(__file__).parent / "fixtures"
ARTICLE: Final = "https://pebble.example.org/quarry"


def feed(
    body: bytes | str, *, url: str = "https://www.news.example.com/feed", sent_as: str = "application/xml"
) -> Page:
    return Page(final_url=Url(url), content_type=sent_as, body=body if isinstance(body, bytes) else body.encode())


def entries(page: Page) -> tuple[Entry, ...]:
    parsed = FeedparserFeeds().parse(page)
    assert isinstance(parsed, Ok)
    return parsed.value


def said(entry: Entry) -> tuple[str, str | None]:
    return entry.title.untrusted_str(), None if entry.excerpt is None else entry.excerpt.untrusted_str()


def at(day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, second, tzinfo=UTC)


@pytest.mark.parametrize(
    ("name", "url", "link", "title", "excerpt", "published"),
    [
        (
            "hacker_news",
            "https://news.ycombinator.com/rss",
            "https://www.example.com/mossdb?lang=c&page=1",
            'Show HN: Mossdb, a "boring" key-value store for C & Zig',
            "Comments",
            at(2, 2, 28, 5),
        ),
        (
            "techcrunch",
            "https://techcrunch.com/feed/",
            "https://techcrunch.com/2026/01/01/nestboxs-birdhouse-gives-back-its-smart-roof/",
            "Nestbox\u2019s birdhouse gives back its smart roof",
            "Nestbox isn't the only birdhouse maker to drop the roof; others, such as Twigly, did too.",
            at(2, 0, 55, 42),
        ),
        (
            "the_verge",
            "https://www.theverge.com/rss/index.xml",
            "https://www.theverge.com/tech/1000001/loomscript-amber-review",
            "Loomscript\u2019s Amber update is a little too cute",
            "The Amber update lives up to its name: it is amber. After a week with it, I can't tell you who it's for. "
            "I mean, I do know who it's [\u2026]",
            at(2, 2, 0),
        ),
        (
            "ars_technica",
            "https://feeds.arstechnica.com/arstechnica/index",
            "https://arstechnica.com/science/2026/01/inventor-says-the-perpetual-kettle-was-always-a-lamp/",
            'Inventor says the "perpetual kettle" was always a lamp',
            "It glows, and it never boiled.",
            at(2, 2, 34, 23),
        ),
        (
            "lwn",
            "https://lwn.net/headlines/newrss",
            "https://lwn.net/Articles/1000001/",
            "Ridgeline changes its release policy",
            "The Ridgeline project has announced that each release will be supported until the next one is made. "
            "Maintaining older releases takes effort & people.",
            at(2, 2, 6, 23),
        ),
        (
            "cloudflare_blog",
            "https://blog.cloudflare.com/rss/",
            "https://blog.cloudflare.com/open-sourcing-puddle/",
            "Open-sourcing Puddle: Lessons from a cache that forgets",
            "We built Puddle to forget on purpose. Now, we\u2019re open-sourcing it "
            "and sharing what we don\u2019t remember.",
            at(2, 2, 0),
        ),
        (
            "github_blog",
            "https://blog.github.com/feed/",
            "https://blog.github.com/engineering/how-we-taught-a-button-to-wait/",
            "How we taught a button to wait",
            "The button was early. In this post, we\u2019re sharing why. "
            "The post How we taught a button to wait appeared first on The GitHub Blog.",
            at(1, 22, 1, 44),
        ),
        (
            "github_releases",
            "https://github.com/sable-otter/otterlint/releases.atom",
            "https://github.com/sable-otter/otterlint/releases/tag/v1.2.305",
            "v1.2.305",
            "What's changed Read Map<K, V> flags (#305) Faster & smaller",
            at(2, 1, 16, 26),
        ),
    ],
)
def test_each_listed_feed_gives_the_originals_their_dates_and_plain_words(
    name: str, url: str, link: str, title: str, excerpt: str, published: datetime
) -> None:
    first = entries(feed((FIXTURES / f"feed_{name}.xml").read_bytes(), url=url))[0]
    assert (first.link, *said(first), first.published_at) == (link, title, excerpt, published)


def test_a_feeds_entries_keep_its_order_whatever_their_links_are() -> None:
    links = [entry.link for entry in entries(feed((FIXTURES / "feed_hacker_news.xml").read_bytes()))]
    assert links == [
        "https://www.example.com/mossdb?lang=c&page=1",
        "http://plain.example.com/vec",
        "https://news.ycombinator.com/item?id=1003",
    ]


def test_the_headline_link_is_the_first_one_that_leaves_the_feeds_host() -> None:
    """Not its own pages, with or without ``www.``, nor an address that is no page."""
    story, own = entries(feed((FIXTURES / "feed_aggregator.xml").read_bytes()))
    assert story.headline_link == "https://pebble.example.org/quarry?a=1&b=2"
    assert (own.headline_link, own.published_at) == (None, None)


def rss(item: str) -> str:
    return f'<rss version="2.0"><channel><title>A feed</title><item>{item}</item></channel></rss>'


def atom(item: str) -> str:
    return f'<feed xmlns="http://www.w3.org/2005/Atom"><title>A feed</title><entry>{item}</entry></feed>'


@pytest.mark.parametrize(
    ("written", "title"),
    [
        (rss("<title>AT&amp;amp;T &amp;lt;b&amp;gt; &lt;b&gt;bold&lt;/b&gt;</title>"), "AT&T <b> bold"),
        (rss("<title>Vec&lt;T&gt; &amp; Q&amp;A</title>"), "Vec<T> & Q&A"),
        (rss("<title>\n  Two\n  lines </title>"), "Two lines"),
        (rss("<title>&lt;p&gt;One&lt;/p&gt;&lt;p&gt;t&lt;i&gt;w&lt;/i&gt;o&lt;/p&gt;</title>"), "One two"),
        (atom('<title type="html">&lt;script&gt;alert(1)&lt;/script&gt;&lt;b&gt;A title&lt;/b&gt;</title>'), "A title"),
        (atom('<title type="text">&lt;b&gt; is &amp;amp; was</title>'), "<b> is &amp; was"),
        (atom('<title type="html">&amp;lt;b&amp;gt; &lt;i&gt;is&lt;/i&gt; R&amp;amp;D</title>'), "<b> is R&D"),
        (
            atom(
                '<title type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">A <em>title</em> &lt;b&gt;</div></title>'
            ),
            "A title <b>",
        ),
        (rss("<link>https://example.com/a</link>"), ""),
    ],
)
def test_a_title_is_plain_text_and_its_entities_are_decoded_once(written: str, title: str) -> None:
    (entry,) = entries(feed(written))
    assert said(entry) == (title, None)


@pytest.mark.parametrize(
    ("date", "published"),
    [
        ("<published>2026-01-02T03:00:00+01:00</published><updated>2026-01-05T00:00:00Z</updated>", at(2, 2, 0)),
        ("<updated>2026-01-05T00:00:00Z</updated>", at(5, 0, 0)),
        ("<published>soon</published>", None),
        ("<published>0000-99-99T99:99:99Z</published>", None),
        ("", None),
    ],
)
def test_an_entrys_date_is_when_it_was_published_else_updated(date: str, published: datetime | None) -> None:
    (entry,) = entries(feed(atom(f"<title>A title</title>{date}")))
    assert entry.published_at == published


def test_relative_links_are_of_the_page_the_feed_came_from() -> None:
    text = '&lt;a href="//[x"&gt;no address&lt;/a&gt; &lt;a href="//elsewhere.example.org/b"&gt;b&lt;/a&gt;'
    (entry,) = entries(feed(rss(f"<link>/a</link><description>{text}</description>")))
    assert (entry.link, entry.headline_link) == ("https://www.news.example.com/a", "https://elsewhere.example.org/b")


@pytest.mark.parametrize(
    "item",
    [
        atom('<title>A post</title><link href=""/>'),
        atom('<title>A post</title><link href="#post-1"/>'),
        rss("<title>A post</title><link>#post-1</link>"),
        rss("<title>A post</title><guid>#1</guid>"),
        rss('<title>A post</title><link xml:base="">#1</link>'),
    ],
)
def test_a_link_to_the_feed_itself_is_none_and_gives_away_no_token(item: str) -> None:
    (entry,) = entries(feed(item, url="https://www.news.example.com/feed?token=a-token#top"))
    assert (entry.link, entry.title.untrusted_str()) == (None, "A post")


@pytest.mark.parametrize(
    ("link", "resolved"),
    [
        ("?p=1", "https://www.news.example.com/blog/feed?p=1"),
        ("post", "https://www.news.example.com/blog/post"),
        ("/post#1", "https://www.news.example.com/post#1"),
        ("https://www.news.example.com/blog/feed", "https://www.news.example.com/blog/feed"),
    ],
)
def test_a_private_feeds_own_pages_are_found_without_its_token(link: str, resolved: str) -> None:
    (entry,) = entries(feed(rss(f"<link>{link}</link>"), url="https://www.news.example.com/blog/feed?token=a-token"))
    assert entry.link == resolved


GOOD: Final = "<item><title>Good</title><link>https://example.com/good</link></item>"


@pytest.mark.parametrize("broken", ["", " & more"], ids=["well-formed", "broken"])
@pytest.mark.parametrize(
    ("reference", "character"),
    [
        ("&#55357;&#56832;", "\U0001f600"),
        ("&#xD83D;&#xde00;", "\U0001f600"),
        ("&#x1F600;", "\U0001f600"),
        ("&#xD800;", "\ufffd"),
        ("&#56832;&#55357;!", "\ufffd\ufffd!"),
        ("&#xDFFF;&#233;", "\ufffd\xe9"),
        ("&#x110000;", "\ufffd"),
        ("&#99999999999;", "\ufffd"),
        (f"&#{'9' * 5000};", "\ufffd"),
        ("&#x00000000000041;", "A"),
        ("&#0000000000;", "\x00"),
        ("&#xD800;&#38;", "\ufffd&"),
    ],
)
def test_a_reference_to_no_character_costs_neither_its_entry_nor_the_feed(
    reference: str, character: str, broken: str
) -> None:
    """Between good neighbours, in a title and in a description, however deep it is wrapped."""
    texts = f"<title>Party {reference}</title><description>&lt;p&gt;Hello {reference}&lt;/p&gt;</description>"
    channel = f"<title>A feed{broken}</title>{GOOD}<item>{texts}</item>{GOOD}"
    first, bad, last = entries(feed(f'<rss version="2.0"><channel>{channel}</channel></rss>'))
    assert first == last
    assert (first.title.untrusted_str(), first.link) == ("Good", "https://example.com/good")
    assert bad.title.untrusted_str() == f"Party {character}"


@pytest.mark.parametrize(
    "written",
    [
        "&lt;p&gt;Hello &#55357;&#56832;&lt;/p&gt;",
        "&lt;p&gt;Hello &amp;#55357;&amp;#56832;&lt;/p&gt;",
        "<![CDATA[<p>Hello &#55357;&#56832;</p>]]>",
    ],
    ids=["escaped", "escaped-twice", "cdata"],
)
def test_an_emoji_written_in_two_halves_is_one_in_markup_too(written: str) -> None:
    (entry,) = entries(feed(rss(f"<description>{written}</description>")))
    assert said(entry) == ("", "Hello \U0001f600")


def test_a_reference_is_made_whole_in_any_encoding() -> None:
    declared = '<?xml version="1.0" encoding="utf-16"?>' + rss("<title>\xe9 &#55357;&#56832;</title>")
    (entry,) = entries(feed(declared.encode("utf-16")))
    assert entry.title.untrusted_str() == "\xe9 \U0001f600"


@pytest.mark.parametrize("broken", ["", " & more"], ids=["well-formed", "broken"])
@pytest.mark.parametrize(
    "element",
    [
        "<gml:pos>45.2 -71.9</gml:pos>",
        "<gml:pos><a><gml:posList>1 2</gml:posList></a></gml:pos>",
        "<image><width><b>1</b></width></image>",
        "<textInput><author>x</author></textInput>",
    ],
)
def test_an_element_the_library_fails_on_costs_only_itself(element: str, broken: str) -> None:
    item = f"<title>A title</title>{element}<link>https://example.com/a</link>"
    channel = f"<title>A feed{broken}</title>{GOOD}<item>{item}</item>{GOOD}"
    spaces = 'version="2.0" xmlns:gml="http://www.opengis.net/gml"'
    first, odd, last = entries(feed(f"<rss {spaces}><channel>{channel}</channel></rss>"))
    assert first == last
    assert (odd.title.untrusted_str(), odd.link) == ("A title", "https://example.com/a")


def test_a_page_that_is_no_feed_is_unparseable_and_an_empty_feed_is_empty() -> None:
    for page in (b"", b"<!doctype html><title>Moved</title><p>We moved.", b'{"a": 1}', b"/etc/hosts"):
        assert FeedparserFeeds().parse(feed(page)) == Err(Unparseable())
    assert entries(feed(b'<rss version="2.0"><channel><title>A feed</title></channel></rss>')) == ()


def test_a_body_that_names_a_file_does_not_open_it(tmp_path: Path) -> None:
    here = tmp_path / "feed.xml"
    here.write_text(rss("<title>From this machine</title>"), encoding="utf-8")
    assert FeedparserFeeds().parse(feed(str(here))) == Err(Unparseable())


def test_an_entity_is_neither_fetched_nor_multiplied(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("hush-hush", encoding="utf-8")
    doctype = f'<!DOCTYPE rss [<!ENTITY a "ha"><!ENTITY b "&a;&a;"><!ENTITY file SYSTEM "file://{secret}">]>'
    (entry,) = entries(feed(doctype + rss("<title>A &b; &file; title</title>")))
    assert "haha" not in entry.title.untrusted_str()
    assert "hush-hush" not in entry.title.untrusted_str()


def test_a_broken_feed_still_gives_what_it_holds() -> None:
    (entry,) = entries(feed(rss("<title>This & that</title><link>https://example.com/a</link><br>")))
    assert (entry.link, entry.title.untrusted_str()) == ("https://example.com/a", "This & that")


def article(body: bytes, sent_as: str = "text/html; charset=utf-8") -> PageText:
    read = TrafilaturaArticles().extract(Page(final_url=Url(ARTICLE), content_type=sent_as, body=body))
    assert isinstance(read, Ok)
    return read.value


def test_an_articles_text_is_its_own_without_what_is_around_it() -> None:
    page = article((FIXTURES / "article.html").read_bytes())
    text = page.text.untrusted_str()
    assert (page.readable, page.title.untrusted_str()) == (True, "Opalridge closes its last quarry")
    assert "fell silent on Thursday" in text
    assert "nineteen & plans" in text
    assert "The council wants a lake." in text
    for around in ("Subscribe", "never read this", "First!", "Privacy"):
        assert around not in text


@pytest.mark.parametrize(
    ("body", "sent_as"),
    [
        ((FIXTURES / "article_walled.html").read_bytes(), "text/html"),
        (b"", "text/html"),
        (b"%PDF-1.7\n1 0 obj << /Title (A title) >> endobj\n" * 20, "application/pdf"),
        (b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 20, "image/png"),
        (b'{"title": "A title"}', "application/json"),
    ],
    ids=["wall", "empty", "pdf", "picture", "json"],
)
def test_a_page_without_an_article_is_unreadable_and_gives_no_title(body: bytes, sent_as: str) -> None:
    page = article(body, sent_as)
    assert (page.readable, page.title.untrusted_str(), page.text.untrusted_str()) == (False, "", "")


@pytest.mark.parametrize(
    ("charset", "sent_as"),
    [
        ("windows-1251", "text/html; charset=windows-1251"),
        ("utf-8", "text/html"),
        ("utf-8", "text/html; charset=no-such"),
    ],
)
def test_an_article_is_read_in_the_charset_it_was_sent_in(charset: str, sent_as: str) -> None:
    words = "Камень снова молчит."
    body = f"<html><body><article><h1>A title</h1><p>{words * 10}</p></article></body></html>".encode(charset)
    assert words in article(body, sent_as).text.untrusted_str()


def test_a_readable_article_gives_its_picture_absolute() -> None:
    page = article((FIXTURES / "article.html").read_bytes())
    assert (page.readable, page.image) == (True, "https://pebble.example.org/pictures/last-quarry.jpg")


def test_a_walled_page_gives_no_picture() -> None:
    """Its picture is the wall's, as its title is."""
    walled = (FIXTURES / "article_walled.html").read_bytes()
    assert b'property="og:image"' in walled
    page = article(walled, "text/html")
    assert (page.readable, page.image) == (False, None)


def test_an_article_without_a_picture_gives_none() -> None:
    body = b"<html><body><article><h1>A title</h1><p>" + b"Words of an article. " * 20 + b"</p></article></body></html>"
    assert article(body).image is None


ROBOTS: Final = '<meta name="robots" content="max-image-preview:none"><meta name="TDM-Reservation" content="1">'
WALL: Final = "<html><head>{}</head><body><form><input name=email></form></body></html>"


@pytest.mark.parametrize(
    ("head", "refused"),
    [
        (ROBOTS, ("summary", "picture")),
        ('<meta name="googlebot" content="nosnippet"><meta name="robots" content="noindex">', ()),
        ("", ()),
    ],
)
def test_an_article_reports_what_it_refuses_read_or_not(head: str, refused: tuple[str, ...]) -> None:
    for page in (
        article((FIXTURES / "article.html").read_bytes().replace(b"</head>", head.encode() + b"</head>")),
        article(WALL.format(head).encode()),
    ):
        assert page.refuses == refused


def test_a_response_header_and_the_markup_both_count() -> None:
    sent = Page(
        final_url=Url(ARTICLE),
        content_type="text/html",
        body=WALL.format('<meta name="robots" content="max-image-preview:none">').encode(),
        robots=("googlebot: max-image-preview:none", "nosnippet"),
    )
    read = TrafilaturaArticles().extract(sent)
    assert isinstance(read, Ok)
    assert read.value.refuses == ("summary", "picture")


def test_a_repository_page_reports_what_it_refuses() -> None:
    body = (FIXTURES / "github_no_readme.html").read_bytes()
    sent = Page(final_url=Url("https://github.com/opalridge/ridgeline"), content_type="text/html", body=body)
    read = GitHubReadme().extract(sent)
    assert isinstance(read, Ok)
    assert read.value.refuses == ()
    read = GitHubReadme().extract(Page(sent.final_url, sent.content_type, body, tdm_reservation=("1",)))
    assert isinstance(read, Ok)
    assert read.value.refuses == ("summary",)
