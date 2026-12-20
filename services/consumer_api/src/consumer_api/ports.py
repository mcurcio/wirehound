"""Consumer API's ports."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NewType, Protocol, final

from pydantic import SecretStr

from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import ViewStory
from contracts.internal.events import StoryChanged
from persistence.ports import TransactionScope, UpsertResult

ETag = NewType("ETag", str)
"""A strong validator, in the header's own form, quotes included."""


@final
@dataclass(frozen=True, slots=True)
class FeedPage:
    stories: tuple[ViewStory, ...]
    etag: ETag
    """Changes exactly when an entry changes. The document's own validator is :meth:`document_etag`."""

    @classmethod
    def of(cls, stories: Sequence[ViewStory]) -> "FeedPage":
        """The page of ``stories``, its validator taken from their ids and revisions, in order, and from the headlines
        that other stories lend them: those change without a new version here."""
        listed = "\n".join(f"{story.story_id} {story.revision} {story.earlier or ''}" for story in stories)
        return cls(stories=tuple(stories), etag=ETag(f'"{hashlib.sha256(listed.encode()).hexdigest()}"'))

    def document_etag(self, renderer: "FeedRenderer") -> ETag:
        """The validator of this page as ``renderer`` writes it: a retitled feed is another document."""
        return ETag(f'"{hashlib.sha256(f"{self.etag} {renderer.fingerprint}".encode()).hexdigest()}"')


class ViewRepository(Protocol):
    async def apply_story(self, story: StoryChanged, *, changed_at: datetime) -> UpsertResult:
        """``upsert_if_newer`` by the story's revision: the highest is kept, whatever order records came in.
        ``changed_at``: the event's time."""
        ...

    async def feed(self, limit: int) -> FeedPage:
        """Stories ``in_feed``, newest ``first_seen`` first, each with the headline of the one it follows."""
        ...


class ConsumerDirectory(Protocol):
    def by_basic(self, username: str, password: SecretStr) -> Consumer | None:
        """Constant-time comparison; ``None`` for any mismatch."""
        ...


class FeedRenderer(Protocol):
    @property
    def fingerprint(self) -> str:
        """Everything but the stories that decides the document: the feed's settings and the way it is written."""
        ...

    def render(self, stories: Sequence[ViewStory]) -> bytes:
        """An Atom (RFC 4287) document: one entry per story, entry id stable per story, title the checked headline,
        link the lead, ``published`` the story's ``first_seen``, ``updated`` its ``changed_at``."""
        ...


class ConsumerApiScope(TransactionScope, Protocol):
    @property
    def view(self) -> ViewRepository: ...
