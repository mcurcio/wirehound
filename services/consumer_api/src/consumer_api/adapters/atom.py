"""``FeedRenderer`` over feedgen."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from html import escape
from importlib.metadata import version
from typing import Final

from feedgen.feed import FeedGenerator

from checked_line.untrusted import storable
from consumer_api.domain.view import ViewStory
from contracts.published import PictureCarrier, StoryPicture, Summary

_NEVER: Final = datetime.fromtimestamp(0, UTC)
"""``updated`` of a feed with no entries: RFC 4287 requires one, and the same page has to render the same bytes."""

_FORMAT: Final = 5
"""Add one when :meth:`FeedgenAtom.render` writes the same stories differently: readers' validators rest on it."""


class FeedgenAtom:
    def __init__(self, *, feed_id: str, title: str, self_url: str) -> None:
        """``feed_id`` a stable URI for the install's feed (a ``tag:`` URI is customary)."""
        self._feed_id = feed_id
        self._title = title
        self._self_url = self_url
        written_by = (_FORMAT, version("feedgen"), feed_id, title, self_url)
        self._fingerprint = hashlib.sha256(repr(written_by).encode()).hexdigest()

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    def render(self, stories: Sequence[ViewStory]) -> bytes:
        feed = FeedGenerator()
        feed.id(self._feed_id)
        feed.title(self._title)
        feed.link(href=self._self_url, rel="self", type="application/atom+xml")
        feed.updated(max((story.told_at for story in stories), default=_NEVER).astimezone(UTC))
        for story in stories:
            entry = feed.add_entry(order="append")
            entry.id(f"urn:uuid:{story.story_id}")
            entry.title(storable(story.headline))
            entry.link(href=story.lead.url, rel="alternate")
            entry.author(name=story.lead.publisher)  # RFC 4287 asks every entry, or the feed, to name one
            entry.published(story.first_seen.astimezone(UTC))
            entry.updated(story.told_at.astimezone(UTC))
            if story.summary is not None:
                entry.summary(storable(_opening(story.summary)), type="text")
            entry.content(_content(story), type="html")
        document: bytes = feed.atom_str()
        return document


def _content(story: ViewStory) -> str:
    """The whole report as HTML, every value escaped: the story's pictures in order, each with what its carriers say of
    it, the summary's opening and key points each with its support, whether the original was read, what the story
    moves on from, and every other report by its publisher. No size or description on a picture: the words beside it
    carry its meaning."""
    parts = [_figure(picture) for picture in story.pictures]
    if story.summary is not None:
        parts.append(_paragraph(_opening(story.summary)))
        if story.summary.key_points:
            points = (
                f"<li>{_escaped(point.line)} <em>({_SUPPORT.get(point.support, _ONE_SOURCE)})</em></li>"
                for point in story.summary.key_points
            )
            parts.append(f"<ul>{''.join(points)}</ul>")
    parts.append(_paragraph(_read(story)))
    if story.earlier is not None:
        parts.append(_paragraph(f"Update to: {story.earlier}"))
    if story.folded_in:
        others = (f'<a href="{_escaped(other.link)}">{_escaped(other.publisher)}</a>' for other in story.folded_in)
        parts.append(f"<p>Also reported by: {', '.join(others)}</p>")
    return "".join(parts)


_ONE_SOURCE: Final = "one source"
_SUPPORT: Final = {
    "corroborated": "several sources",
    "single-source": _ONE_SOURCE,
    "disputed": "disputed",
    "superseded": "superseded",
}
"""How a key point is held, as a reader is told it; an unknown support reads as ``single-source``."""


def _figure(picture: StoryPicture) -> str:
    """One picture, and under it what each carrier says of it (its caption and credit, the publisher's words), each
    line led by that publisher. No caption when no carrier says anything."""
    said = [
        _escaped(f"{carrier.publisher}: {' '.join(_said(carrier))}")
        for carrier in picture.carried_by
        if any(_said(carrier))
    ]
    image = f'<img src="{_escaped(picture.url)}" alt="" referrerpolicy="no-referrer">'
    caption = f"<figcaption>{'<br>'.join(said)}</figcaption>" if said else ""
    return f"<figure>{image}{caption}</figure>"


def _said(carrier: PictureCarrier) -> tuple[str, ...]:
    """The carrier's caption and credit: the publisher's own words, shown as theirs (led by its name) and escaped,
    which ``StoryChanged`` allows them alone of outside texts."""
    caption, credit = (storable(text.untrusted_str()).strip() for text in (carrier.caption, carrier.credit))
    return tuple(part for part in (caption, f"Credit: {credit}" if credit else "") if part)


def _opening(summary: Summary) -> str:
    return " ".join(each.line for each in summary.opening)


def _read(story: ViewStory) -> str:
    """Whether the lead's original was read, and whether what the entry says comes from it."""
    publisher = story.lead.publisher
    if not story.lead.readable:
        return f"The original at {publisher} could not be read; this entry is from its titles only."
    if story.summary is None:
        return f"The original at {publisher} was read; it is not summarised here."
    return f"Summarised from the original at {publisher}."


def _paragraph(text: str) -> str:
    return f"<p>{_escaped(text)}</p>"


def _escaped(text: str) -> str:
    """For HTML text and for a quoted attribute alike: ``html.escape`` escapes both quotes."""
    return escape(storable(text), quote=True)
