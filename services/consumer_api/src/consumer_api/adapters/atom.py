"""``FeedRenderer`` over feedgen."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from typing import Final

from feedgen.feed import FeedGenerator

from checked_line.untrusted import storable
from consumer_api.domain.view import ViewStory

_NEVER: Final = datetime.fromtimestamp(0, UTC)
"""``updated`` of a feed with no entries: RFC 4287 requires one, and the same page has to render the same bytes."""

_FORMAT: Final = 2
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
        feed.updated(max((story.first_seen for story in stories), default=_NEVER).astimezone(UTC))
        for story in stories:
            entry = feed.add_entry(order="append")
            entry.id(f"urn:uuid:{story.story_id}")
            entry.title(storable(story.headline))
            entry.link(href=story.lead.url, rel="alternate")
            entry.author(name=story.lead.publisher)  # RFC 4287 asks every entry, or the feed, to name one
            first_seen = story.first_seen.astimezone(UTC)
            entry.published(first_seen)
            entry.updated(first_seen)  # nothing shown of a story changes yet
        document: bytes = feed.atom_str()
        return document
