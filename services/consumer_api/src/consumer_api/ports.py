"""Consumer API's ports."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NewType, Protocol, final

from pydantic import SecretStr

from consumer_api.domain.consumers import Consumer
from consumer_api.domain.view import ViewStory
from contracts.ids import StoryId
from contracts.internal.events import StoryChanged, StoryGone, StoryJudged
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


@final
@dataclass(frozen=True, slots=True, order=True)
class Told:
    """A place in the order stories were told: by ``told_at``, then by id. Pages of ``/v1/stories`` start after one."""

    told_at: datetime
    story_id: StoryId


class ViewRepository(Protocol):
    async def apply_story(self, story: StoryChanged) -> UpsertResult:
        """``upsert_if_newer`` by the story's revision: the highest is kept, whatever order records came in. ``"stale"``
        also when the story is gone at that revision or a later one."""
        ...

    async def apply_gone(self, gone: StoryGone) -> UpsertResult:
        """The story is no more: its entry leaves the feed, and a record of it with a lower revision is ``"stale"``
        from now on. ``"stale"`` when a gone record at that revision or a later one is held."""
        ...

    async def apply_verdict(self, judged: StoryJudged) -> UpsertResult:
        """``upsert_if_newer`` by the verdict's ``seq``: the latest verdict is kept, whatever order they came in."""
        ...

    async def told_after(self, after: Told, limit: int, *, kept_only: bool = False) -> tuple[ViewStory, ...]:
        """Up to ``limit`` stories ``in_feed`` (and, with ``kept_only``, ``kept``) told after ``after`` (by
        ``told_at``, then id), the earliest first, each with its verdict."""
        ...

    async def story(self, story_id: StoryId) -> ViewStory | None:
        """One story ``in_feed``, with its verdict; ``None`` when there is none (or it is not ``in_feed``)."""
        ...

    async def feed(self, limit: int, *, kept_only: bool = False) -> FeedPage:
        """Stories ``in_feed`` (and, with ``kept_only``, ``kept``), newest ``first_seen`` first, each with the headline
        of the one it follows and its verdict."""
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
        link the lead, ``published`` the story's ``first_seen``, ``updated`` its ``told_at``."""
        ...


class ConsumerApiScope(TransactionScope, Protocol):
    @property
    def view(self) -> ViewRepository: ...
