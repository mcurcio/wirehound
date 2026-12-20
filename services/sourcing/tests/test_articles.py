"""The raw layer at ``reader="http"``: what an item's evidence becomes as an ``ArticleRendered``."""

from datetime import UTC, datetime
from typing import Final

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, SourceId, Url
from contracts.internal.events import SourceTitle
from contracts.internal.fetch import PageResult, PreviewRefusal
from contracts.published import Passage, Picture, PreviewRules
from primitives.result import Ok
from sourcing.domain.articles import MAX_BODY_BYTES, rendered_of
from sourcing.domain.items import NO_PAGE, Evidence, PageSaid


def _checked(raw: str) -> CheckedLink:
    match check_link(raw):
        case Ok(value=link):
            return link
        case refused:
            raise AssertionError(refused)


LINK: Final = _checked("https://news.example.com/a")
PICTURE: Final = _checked("https://news.example.com/a.jpg")
NOW: Final = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
ITEM: Final = ItemId("0" * 64)


def _page(text: str, *, readable: bool = True, final_url: str = "https://news.example.com/a?x=1") -> PageResult:
    return PageResult(
        kind="article",
        final_url=Url(final_url),
        title=UntrustedText("A title"),
        text=UntrustedText(text),
        readable=readable,
        lang="en",
    )


def _saved(
    text: str, *, readable: bool = True, image: CheckedLink | None = None, refuses: tuple[PreviewRefusal, ...] = ()
) -> Evidence:
    said = PageSaid(
        title=UntrustedText("A title"),
        text=UntrustedText(text if readable else ""),
        readable=readable,
        image=image,
        refuses=refuses,
    )
    titles = (SourceTitle(source_id=SourceId("feed"), title=UntrustedText("A title"), since=1),)
    return Evidence(revision=3, page=said, title_since=2, source_titles=titles)


def test_one_passage_per_paragraph_after_the_preview_picture() -> None:
    article = rendered_of(
        item_id=ITEM,
        link=LINK,
        publisher=Host("news.example.com"),
        saved=_saved("First.\n\n  Second.\n", image=PICTURE),
        page=_page("First.\n\n  Second.\n"),
        read_at=NOW,
    )
    assert article.body == (
        Picture(url=PICTURE, preview=True),
        Passage(text=UntrustedText("First.")),
        Passage(text=UntrustedText("Second.")),
    )
    assert (article.seq, article.revision, article.title_since) == (3, 3, 2)
    assert (article.readable, article.reader, article.lang) == (True, "http", "en")
    assert article.final_url == _checked("https://news.example.com/a?x=1")


def test_a_page_that_could_not_be_read_has_no_passages_and_says_why() -> None:
    article = rendered_of(
        item_id=ITEM,
        link=LINK,
        publisher=Host("news.example.com"),
        saved=_saved("", readable=False),
        page=_page("", readable=False),
        read_at=NOW,
    )
    assert (article.body, article.unreadable) == ((), "no-body")


def test_a_failed_fetch_keeps_the_held_text_and_ends_at_the_items_own_address() -> None:
    article = rendered_of(
        item_id=ITEM, link=LINK, publisher=Host("news.example.com"), saved=_saved("Kept."), page=None, read_at=NOW
    )
    assert article.body == (Passage(text=UntrustedText("Kept.")),)
    assert (article.final_url, article.lang, article.readable) == (LINK, None, True)
    first = Evidence(revision=1, page=NO_PAGE, title_since=1, source_titles=())
    never = rendered_of(
        item_id=ITEM, link=LINK, publisher=Host("news.example.com"), saved=first, page=None, read_at=NOW
    )
    assert (never.body, never.unreadable) == ((), "no-body")


def test_what_a_page_refuses_is_in_its_rules() -> None:
    article = rendered_of(
        item_id=ITEM,
        link=LINK,
        publisher=Host("news.example.com"),
        saved=_saved("Text.", image=PICTURE, refuses=("summary", "picture")),
        page=_page("Text."),
        read_at=NOW,
    )
    assert article.rules == PreviewRules(nosnippet=True, max_image_preview="none")


def test_a_body_past_its_bound_is_cut_between_whole_passages() -> None:
    line = "x" * 1000
    text = "\n".join([line] * (MAX_BODY_BYTES // 1000 + 5))
    article = rendered_of(
        item_id=ITEM, link=LINK, publisher=Host("news.example.com"), saved=_saved(text), page=_page(text), read_at=NOW
    )
    assert article.shortened
    assert len(article.body) == MAX_BODY_BYTES // 1000
    assert len(article.model_dump_json(by_alias=True).encode()) < 256 * 1024
