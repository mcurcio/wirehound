"""Consumer API's ports (interfaces §8)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NewType, Protocol, final

from pydantic import SecretStr

from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import ViewStory
from contracts.internal.events import StoryChanged
from persistence.ports import TransactionScope, UpsertResult

ETag = NewType("ETag", str)
"""A strong validator of the feed document: changes exactly when an entry in it changes."""


@final
@dataclass(frozen=True, slots=True)
class FeedPage:
    stories: tuple[ViewStory, ...]
    etag: ETag


class ViewRepository(Protocol):
    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        """``upsert_if_newer`` by the story's version."""
        ...

    async def feed(self, limit: int) -> FeedPage:
        """Stories ``in_feed``, newest ``last_seen`` first."""
        ...


class ConsumerDirectory(Protocol):
    def by_basic(self, username: str, password: SecretStr) -> Consumer | None:
        """Constant-time comparison; ``None`` for any mismatch."""
        ...


class FeedRenderer(Protocol):
    def render(self, stories: Sequence[ViewStory]) -> bytes:
        """An Atom (RFC 4287) document: one entry per story, entry id stable per story, title the checked headline,
        link the lead, ``updated`` the story's ``last_seen``."""
        ...


class ConsumerApiScope(TransactionScope, Protocol):
    @property
    def view(self) -> ViewRepository: ...
