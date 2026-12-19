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
from contracts.published import Summary

_NEVER: Final = datetime.fromtimestamp(0, UTC)
"""``updated`` of a feed with no entries: RFC 4287 requires one, and the same page has to render the same bytes."""

_FORMAT: Final = 4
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
        feed.updated(max((story.changed_at for story in stories), default=_NEVER).astimezone(UTC))
        for story in stories:
            entry = feed.add_entry(order="append")
            entry.id(f"urn:uuid:{story.story_id}")
            entry.title(storable(story.headline))
            entry.link(href=story.lead.url, rel="alternate")
            entry.author(name=story.lead.publisher)  # RFC 4287 asks every entry, or the feed, to name one
            entry.published(story.first_seen.astimezone(UTC))
            entry.updated(story.changed_at.astimezone(UTC))
            if story.summary is not None:
                entry.summary(storable(_opening(story.summary)), type="text")
            entry.content(_content(story), type="html")
        document: bytes = feed.atom_str()
        return document


def _content(story: ViewStory) -> str:
    """The whole report as HTML, every value escaped: the lead's picture, the summary's opening and key points, whether
    the original was read, what the story moves on from, and every other report by its publisher. No size or
    description on the picture: the words beside it carry its meaning."""
    parts = []
    if story.lead.image is not None:
        parts.append(f'<img src="{_escaped(story.lead.image)}" alt="" referrerpolicy="no-referrer">')
    if story.summary is not None:
        parts.append(_paragraph(_opening(story.summary)))
        if story.summary.key_points:
            points = (f"<li>{_escaped(point.line)}</li>" for point in story.summary.key_points)
            parts.append(f"<ul>{''.join(points)}</ul>")
    parts.append(_paragraph(_read(story)))
    if story.earlier is not None:
        parts.append(_paragraph(f"Update to: {story.earlier}"))
    if story.folded_in:
        others = (f'<a href="{_escaped(other.link)}">{_escaped(other.publisher)}</a>' for other in story.folded_in)
        parts.append(f"<p>Also reported by: {', '.join(others)}</p>")
    return "".join(parts)


def _opening(summary: Summary) -> str:
    return " ".join(summary.opening)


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
