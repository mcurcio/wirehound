"""Inside event payloads (interfaces §7). Each names its type and topic once; ``subject()`` is its Kafka key."""

from typing import ClassVar, Literal, final

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import Host, Instant, ItemId, ReadId, SourceId, StoryId, Url
from contracts.internal.fetch import GitHubRepo
from contracts.protocol import EventPayload, EventType, LogicalTopic, ServiceName
from contracts.published import Lead


@final
class Tick(EventPayload):
    """From the clock on one fixed schedule (every minute). Carries no install data. Key ``"tick"``."""

    event_type: ClassVar[EventType] = "news.tick.v1"
    event_topic: ClassVar[LogicalTopic] = "reads"
    slot: Instant
    """The cron minute (seconds zero): two clock pods firing in one minute send the same slot."""

    def subject(self) -> str:
        return "tick"


@final
class ReadDue(EventPayload):
    """Sourcing to itself: one per source the start-checked list says is due at the slot. Key: ``sourceId``."""

    event_type: ClassVar[EventType] = "news.read.due.v1"
    event_topic: ClassVar[LogicalTopic] = "reads"
    read_id: ReadId
    source_id: SourceId

    def subject(self) -> str:
        return self.source_id


@final
class ArticleTarget(WireModel):
    kind: Literal["article"] = "article"
    url: Url


@final
class ReadmeTarget(WireModel):
    kind: Literal["readme"] = "readme"
    repo: GitHubRepo


@final
class FetchDue(EventPayload):
    """Sourcing to itself: one per newly seen item with no evidence yet (one fetch per call, rule 4).
    Key: ``itemId``."""

    event_type: ClassVar[EventType] = "news.fetch.due.v1"
    event_topic: ClassVar[LogicalTopic] = "reads"
    item_id: ItemId
    what: ArticleTarget | ReadmeTarget

    def subject(self) -> str:
        return self.item_id


@final
class ItemSeen(EventPayload):
    """A fact: one per item per read; natural key ``(itemId, readId)``. Key: ``itemId``."""

    event_type: ClassVar[EventType] = "news.item.seen.v1"
    event_topic: ClassVar[LogicalTopic] = "items"
    item_id: ItemId
    read_id: ReadId
    link: CheckedLink
    source_id: SourceId
    publisher: Host
    sighted_at: Instant
    published_at: Instant | None = None
    """As the source states it: a fact, never an age judgement."""

    def subject(self) -> str:
        return self.item_id


@final
class ItemEvidence(EventPayload):
    """State: the reply to a ``FetchDue``; ``revision`` +1 when a re-fetch changes the text. Key: ``itemId``.

    The only payload carrying an original's text; ``items`` is read by the judging services only."""

    event_type: ClassVar[EventType] = "news.item.evidence.v1"
    event_topic: ClassVar[LogicalTopic] = "items"
    item_id: ItemId
    revision: int
    title: UntrustedText
    text: UntrustedText
    """Capped (placeholder 256 KiB) below the broker's message limit; empty when unreadable."""
    readable: bool
    fetched_at: Instant

    def subject(self) -> str:
        return self.item_id


@final
class Member(WireModel):
    item_id: ItemId
    source_id: SourceId
    publisher: Host


@final
class StoryChanged(EventPayload):
    """State: a story's current version. No outside text but the checked headline. Key: ``storyId``.

    M2 adds ``significance`` and ``momentum`` (a co-change of every consumer of this model)."""

    event_type: ClassVar[EventType] = "news.story.changed.v1"
    event_topic: ClassVar[LogicalTopic] = "stories"
    story_id: StoryId
    version: int
    follows: StoryId | None = None
    headline: CheckedLine
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...]
    first_seen: Instant
    last_seen: Instant

    def subject(self) -> str:
        return str(self.story_id)


@final
class ReplayRequested(EventPayload):
    """A copy's "send me your current state" (rule 7); only ``topic``'s owner answers. Key: ``topic``. (S4)"""

    event_type: ClassVar[EventType] = "news.replay.requested.v1"
    event_topic: ClassVar[LogicalTopic] = "replays"
    topic: LogicalTopic
    """Whose current state is wanted; only that topic's owner answers."""
    requester: ServiceName
    reason: Literal["empty-copy", "operator", "new-contract"]
    after: str | None = None
    """The owner's paging mark: each page ends with the next request."""

    def subject(self) -> str:
        return self.topic
