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

_NEVER: Final = datetime.fromtimestamp(0, UTC)
"""``updated`` of a feed with no entries: RFC 4287 requires one, and the same page has to render the same bytes."""

_FORMAT: Final = 3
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
            if shown := _summary(story):
                entry.summary(shown, type="html")
        document: bytes = feed.atom_str()
        return document


def _summary(story: ViewStory) -> str:
    """As HTML, every value escaped: its summary's sentences, one paragraph each (the opening's, then the key
    points'), what it moves on from, and who else reports it."""
    said = () if story.summary is None else (*story.summary.opening, *story.summary.key_points)
    parts = [_paragraph(line) for line in said]
    if story.earlier is not None:
        parts.append(_paragraph(f"Update to: {story.earlier}"))
    if story.folded_in:
        links = (f'<li><a href="{escape(link)}">{escape(link)}</a></li>' for link in story.folded_in)
        parts.append(f"<p>Also reported here:</p><ul>{''.join(links)}</ul>")
    return "".join(parts)


def _paragraph(text: str) -> str:
    return f"<p>{escape(storable(text))}</p>"
