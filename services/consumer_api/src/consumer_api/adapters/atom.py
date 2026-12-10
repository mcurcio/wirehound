"""``FeedRenderer`` over feedgen."""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

from feedgen.feed import FeedGenerator

from consumer_api.domain.view import ViewStory

_NEVER: Final = datetime.fromtimestamp(0, UTC)
"""``updated`` of a feed with no entries: RFC 4287 requires one, and the same page has to render the same bytes."""

_NOT_XML: Final = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
"""Outside XML 1.0's characters: one in one headline would fail the whole document."""


class FeedgenAtom:
    def __init__(self, *, feed_id: str, title: str, self_url: str) -> None:
        """``feed_id`` a stable URI for the install's feed (a ``tag:`` URI is customary)."""
        self._feed_id = feed_id
        self._title = title
        self._self_url = self_url

    def render(self, stories: Sequence[ViewStory]) -> bytes:
        feed = FeedGenerator()
        feed.id(self._feed_id)
        feed.title(self._title)
        feed.link(href=self._self_url, rel="self", type="application/atom+xml")
        feed.updated(max((story.last_seen for story in stories), default=_NEVER).astimezone(UTC))
        for story in stories:
            entry = feed.add_entry(order="append")
            entry.id(f"urn:uuid:{story.story_id}")
            entry.title(_NOT_XML.sub("", story.headline))
            entry.link(href=story.lead.url, rel="alternate")
            entry.author(name=story.lead.publisher)  # RFC 4287 asks every entry, or the feed, to name one
            entry.published(story.first_seen.astimezone(UTC))
            entry.updated(story.last_seen.astimezone(UTC))
        document: bytes = feed.atom_str()
        return document
