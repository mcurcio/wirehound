"""``FeedRenderer`` over feedgen."""

from collections.abc import Sequence

from consumer_api.domain.view import ViewStory


class FeedgenAtom:
    def __init__(self, *, feed_id: str, title: str, self_url: str) -> None:
        """``feed_id`` a stable URI for the install's feed (a ``tag:`` URI is customary)."""
        raise NotImplementedError

    def render(self, stories: Sequence[ViewStory]) -> bytes:
        raise NotImplementedError
