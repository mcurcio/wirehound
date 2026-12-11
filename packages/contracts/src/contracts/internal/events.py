"""Inside event payloads (interfaces §7). Each names its type and topic once; ``subject()`` is its Kafka key."""

from typing import ClassVar, Final, Literal, Self, final

from pydantic import Field, model_validator

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import Host, Instant, ItemId, ReadId, SourceId, StoryId, Url
from contracts.internal.fetch import GitHubRepo
from contracts.protocol import EventPayload, EventType, LogicalTopic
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
    title: UntrustedText
    """The source's own title for the entry, bounded; empty when it gave none. It is enough for a story when the page
    behind the link cannot be read."""
    excerpt: UntrustedText | None = None
    """The source's own words about the entry (a feed's summary), bounded; ``None`` when it gave none."""
    sighted_at: Instant
    published_at: Instant | None = None
    """As the source states it: a fact, never an age judgement."""

    def subject(self) -> str:
        return self.item_id


@final
class ItemEvidence(EventPayload):
    """State: what the item's address says now, by its page and by the source that shows it. Key: ``itemId``.

    The only payload carrying an original's text; ``items`` is read by the judging services only."""

    event_type: ClassVar[EventType] = "news.item.evidence.v1"
    event_topic: ClassVar[LogicalTopic] = "items"
    item_id: ItemId
    revision: int = Field(ge=1)
    """Counts what the address has said, from 1: one more each time a fetch finds that anything it says is different
    (``sourcing.domain.items.revision_of``): the title or the text of a page that was read, or the title a source gives
    it. Nobody has asked yet what the difference means: whether it is news is Story desk's to decide."""
    source_title: UntrustedText
    """What a source calls the item: the title that changed last, so two sources that call it differently never take
    turns here. Empty when the source gave none."""
    source_title_since: int = Field(ge=1)
    """The revision that brought ``source_title``. Later than a story's :attr:`Member.revision`, the source has renamed
    the item since, and a text that comes with it is not simply the first one."""
    title: UntrustedText
    """The page's own; empty when it has none that can be trusted. A page that cannot be read any more keeps the title
    and the text it had."""
    text: UntrustedText
    """Capped (placeholder 256 KiB) below the broker's message limit; empty when the page could never be read."""
    readable: bool
    """Whether ``text`` was read. With :attr:`Member.readable` it tells the first text of an address from another."""
    fetched_at: Instant

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if not self.readable and self.text.untrusted_str():
            raise ValueError("a page that could not be read has no text")
        if self.source_title_since > self.revision:
            raise ValueError("a title cannot be newer than the revision it is in")
        return self

    def subject(self) -> str:
        return self.item_id


MAX_SUMMARY_LINES: Final = 3


@final
class Member(WireModel):
    """One item in a story. ``(item_id, revision)`` names what of it is there: an address that changed for good is in
    two stories, what it said before in one and what it says now in the one that follows it."""

    item_id: ItemId
    revision: int = Field(ge=1)
    """``ItemEvidence.revision`` of the newest of the item this story holds."""
    readable: bool
    """Whether that was a text. ``False``: the item is here by its titles alone."""
    source_id: SourceId
    publisher: Host
    link: CheckedLink
    """The item's own address, so that a reader can be shown everything a story was made from."""


@final
class StoryChanged(EventPayload):
    """State: a story's current version. No outside text but the checked headline. Key: ``storyId``.

    M2 adds ``significance`` and ``momentum`` (a co-change of every consumer of this model)."""

    event_type: ClassVar[EventType] = "news.story.changed.v1"
    event_topic: ClassVar[LogicalTopic] = "stories"
    story_id: StoryId
    version: int
    """Only grows, also when Story desk's database was restored to an earlier time: it counts in milliseconds of the
    clock (``story_desk.domain.story.next_version``). Compare it; read nothing else in it."""
    follows: StoryId | None = None
    """The story this one moves on from."""
    headline: CheckedLine
    summary: tuple[CheckedLine, ...] = Field(default=(), max_length=MAX_SUMMARY_LINES)
    """What the original says, in one to three lines; empty when its page could not be read or none was
    written."""
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...]
    first_seen: Instant
    last_seen: Instant
    """Both times as of this version: another sighting alone sends no event."""

    def subject(self) -> str:
        return str(self.story_id)
