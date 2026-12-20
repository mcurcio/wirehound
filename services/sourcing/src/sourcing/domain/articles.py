"""The raw layer at ``reader="http"``: an item's held evidence as an ``ArticleRendered``.

One record per evidence revision, so ``seq`` is the revision: a receiver keeps the highest, and a replay of the same
revision is a repeat it drops. The plain fetch has no layout, so the body is the extracted text, one passage per
paragraph, after the page's own preview picture when it declared one. RS9's browser Reader fills the body itself."""

from collections.abc import Iterator
from datetime import datetime
from typing import Final

from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId
from contracts.internal.events import ArticleRendered
from contracts.internal.fetch import PageResult
from contracts.published import BodyPart, Passage, Picture, PreviewRules
from primitives.result import Ok
from sourcing.domain.items import Evidence

MAX_BODY_BYTES: Final = 240 * 1024
"""Passage text kept in one record (placeholder): the event stays under the topic's 256 KiB bound with its other fields.
Past it the body is cut between whole passages and marked ``shortened``."""

HTTP_READER: Final = "http"
HTTP_READER_VERSION: Final = "http-1"
HTTP_EXTRACTOR: Final = "trafilatura"
NO_BODY: Final = "no-body"


def rendered_of(
    *,
    item_id: ItemId,
    link: CheckedLink,
    publisher: Host,
    saved: Evidence,
    page: PageResult | None,
    read_at: datetime,
) -> ArticleRendered:
    """``page``: this reading's result, ``None`` when the fetch failed. ``saved`` can then still be a new revision (a
    source renamed the item) holding the page read before: its text is kept, and the page's own facts (where it ended,
    its language, its dates) are not known."""
    said = saved.page
    passages = tuple(_passages(said.text)) if said.readable else ()
    kept, shortened = _within(passages)
    body: list[BodyPart] = []
    if said.image is not None:
        body.append(Picture(url=said.image, preview=True))
    body.extend(kept)
    return ArticleRendered(
        item_id=item_id,
        seq=saved.revision,
        revision=saved.revision,
        link=link,
        final_url=_checked(page.final_url if page is not None else None) or link,
        canonical=_checked(page.canonical if page is not None else None),
        publisher=publisher,
        source_titles=saved.source_titles,
        title=said.title,
        title_since=saved.title_since,
        lang=page.lang if page is not None else None,
        published_at=page.published_at if page is not None else None,
        modified_at=page.modified_at if page is not None else None,
        body=tuple(body),
        unreadable=None if said.readable else _unreadable(page),
        partial=page.partial if page is not None else False,
        shortened=shortened,
        rules=_rules(saved, page),
        reader=HTTP_READER,
        reader_version=page.reader_version if page is not None else HTTP_READER_VERSION,
        extractor_version=page.extractor_version if page is not None else HTTP_EXTRACTOR,
        read_at=read_at,
    )


def _passages(text: UntrustedText) -> Iterator[Passage]:
    for line in text.untrusted_str().splitlines():
        if line.strip():
            yield Passage(text=UntrustedText(line.strip()))


def _within(passages: tuple[Passage, ...]) -> tuple[tuple[Passage, ...], bool]:
    used = 0
    for index, passage in enumerate(passages):
        used += len(passage.text.untrusted_str().encode())
        if used > MAX_BODY_BYTES:
            return passages[:index], True
    return passages, False


def _checked(raw: str | None) -> CheckedLink | None:
    if raw is None:
        return None
    match check_link(raw):
        case Ok(value=checked):
            return checked
        case _:
            return None


def _unreadable(page: PageResult | None) -> str:
    """The Reader's reason when it gave one; else ``no-body``, also for a fetch that failed."""
    return page.unreadable if page is not None and page.unreadable is not None else NO_BODY


def _rules(saved: Evidence, page: PageResult | None) -> PreviewRules:
    """The page's stated rules, with the refusals evidence keeps folded in: they come from the reading that brought the
    text, which may be older than this one."""
    stated = page.rules if page is not None else PreviewRules()
    refuses = saved.page.refuses
    return PreviewRules(
        nosnippet=stated.nosnippet or "summary" in refuses,
        max_snippet=stated.max_snippet,
        noarchive=stated.noarchive,
        max_image_preview="none" if "picture" in refuses else stated.max_image_preview,
        unavailable_after=stated.unavailable_after,
        tdm_reserved=stated.tdm_reserved,
    )
