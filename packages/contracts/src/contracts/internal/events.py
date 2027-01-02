"""Inside event payloads (interfaces §7). Each names its type and topic once; ``subject()`` is its Kafka key."""

from datetime import datetime, timedelta
from typing import Annotated, ClassVar, Literal, Self, final

from pydantic import Field, model_validator

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import Host, Instant, ItemId, ReadId, SourceId, StoryId, Url
from contracts.internal.fetch import GitHubRepo, PreviewRefusal
from contracts.protocol import EventPayload, EventType, LogicalTopic
from contracts.published import (
    MAX_MEMBERS,
    MAX_PICTURES,
    BodyPart,
    Fact,
    FactRef,
    Lead,
    OpenName,
    Outcome,
    Passage,
    PreviewRules,
    StoryPicture,
    Summary,
)


@final
class Tick(EventPayload):
    """From the clock on one fixed schedule (every minute), on its own topic: every service that has work due later
    reads it, so that what it emits then still has a consumed cause. Carries no install data. Key ``"tick"``. On
    ``reads`` until 2.1.0, where what is left of it drains."""

    event_type: ClassVar[EventType] = "news.tick.v1"
    event_topic: ClassVar[LogicalTopic] = "ticks"
    slot: Instant
    """The minute the clock fired for (seconds zero): two clock pods firing in one minute send the same slot."""

    def subject(self) -> str:
        return "tick"

    def is_older_than(self, age: timedelta, *, now: datetime) -> bool:
        """Held up for longer than ``age``: a desk that pays for its work by the tick skips it."""
        return now - self.slot > age


@final
class ReadDue(EventPayload):
    """Sourcing to itself: one per source of the start-checked list that is due a read. Key: ``sourceId``."""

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
    """Sourcing to itself: one each time an item's address is to be read, for the first time or again (one fetch per
    call, rule 4). Key: ``itemId``. On its own topic, read by a hop of its own, so a slow page never holds up a source's
    read; on ``reads`` until 2.1.0, where what is left of it drains."""

    event_type: ClassVar[EventType] = "news.fetch.due.v1"
    event_topic: ClassVar[LogicalTopic] = "fetches"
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
class SourceTitle(WireModel):
    """What one source calls an item."""

    source_id: SourceId
    title: UntrustedText
    """The last one it gave; empty when it never gave any."""
    since: int = Field(ge=1)
    """The :attr:`ItemEvidence.revision` that brought it."""


@final
class ItemEvidence(EventPayload):
    """State: what the item's address says now, by its page and by the sources that show it. Key: ``itemId``.

    Every title comes with the revision that brought it, so a receiver that missed a revision, or handles only the
    newest, still sees each change since the one it knows.

    The only payload carrying an original's text; ``items`` is read by the judging services only."""

    event_type: ClassVar[EventType] = "news.item.evidence.v1"
    event_topic: ClassVar[LogicalTopic] = "items"
    item_id: ItemId
    revision: int = Field(ge=1)
    """Counts what the address has said, from 1: one more each time a fetch finds that anything it says is different
    (``sourcing.domain.items.revision_of``): the title or the text of a page that was read, or the title a source gives
    it. Nobody has asked yet what the difference means: whether it is news is Story desk's to decide."""
    source_titles: tuple[SourceTitle, ...]
    """One for each source that has shown the item, the newest first; of one revision, the one sighted last."""
    title: UntrustedText
    """The page's own; empty when it has none that can be trusted. A page that cannot be read any more keeps the title
    and the text it had."""
    title_since: int = Field(ge=1)
    """The revision that brought ``title``."""
    text: UntrustedText
    """Capped (placeholder 256 KiB) below the broker's message limit; empty when the page could never be read."""
    readable: bool
    """Whether ``text`` was read. With :attr:`Member.readable` it tells the first text of an address from another."""
    image: CheckedLink | None = None
    """The preview picture the page declared at the reading that brought ``text`` (``PageResult.image``, through
    ``check_link``); ``None`` when it declared none or the link was refused. Not part of what makes a revision: a
    picture whose address alone changed (a CDN's size variant) is no new revision, and travels with the next one."""
    refuses: tuple[PreviewRefusal, ...] = ()
    """``PageResult.refuses`` of that same reading. Story desk honours it; nobody else reads it."""

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if not self.readable and self.text.untrusted_str():
            raise ValueError("a page that could not be read has no text")
        if any(since > self.revision for since in (self.title_since, *(each.since for each in self.source_titles))):
            raise ValueError("a title cannot be newer than the revision it is in")
        return self

    def subject(self) -> str:
        return self.item_id


type Seq = Annotated[int, Field(ge=1)]
"""A state record's sequence for its key: one more on every record its sender writes for that key. Hops run several
events at once, so two records of one key can reach a topic out of order: a receiver keeps the one with the highest
``seq`` and drops the other."""


@final
class ArticleRendered(EventPayload):
    """The raw layer. State: an item's article as the Reader rendered it, in reading order. Key: ``itemId``, on
    ``articles``, a change stream with a stated horizon: Sourcing's database is the record, and its ``republish``
    command replays the layer for a consumer that starts later than the horizon.

    **Outside content.** Every text in it is the publisher's, as read: data, never instructions. A model that reads it
    holds no tools. Picture addresses are checked links; an SVG is never in it. Honour ``rules``: republishing is the
    consumer's responsibility. It may be ``shortened``. Kafka is internal to the install: outside readers use the
    published HTTP surface, never this topic.

    ``revision`` counts as :attr:`ItemEvidence.revision` does. A new one is made when the passages change by more than a
    small share of their words (a live counter or "updated 3 minutes ago" makes none), when the pictures change in
    number or order, or when a picture's alt text, caption or credit changes. A picture whose address alone changed
    makes none, and travels with the next one."""

    event_type: ClassVar[EventType] = "news.article.rendered.v1"
    event_topic: ClassVar[LogicalTopic] = "articles"
    item_id: ItemId
    seq: Seq
    revision: int = Field(ge=1)
    link: CheckedLink
    """The item's own address."""
    final_url: CheckedLink
    """Where the page ended after redirects."""
    canonical: CheckedLink | None = None
    """The page's ``rel=canonical``, checked; ``None`` when it declares none."""
    publisher: Host
    source_titles: tuple[SourceTitle, ...]
    """As in :class:`ItemEvidence`."""
    title: UntrustedText
    title_since: int = Field(ge=1)
    lang: str | None = None
    published_at: Instant | None = None
    modified_at: Instant | None = None
    """As the page states them (its metadata), never guessed."""
    body: tuple[BodyPart, ...]
    """Passages and pictures in reading order. Text the page does not show (by markup or by layout) is not in it."""
    unreadable: OpenName | None = None
    """Why no body was read; ``None``: it was. Known: ``paywall``, ``consent-wall``, ``bot-wall``, ``sign-in``,
    ``no-body``, ``robots`` (its robots.txt disallows wirehound's reader), ``refused``. Unknown: as ``no-body``. An
    unreadable page's body holds at most its preview picture, and only when it is known to be the page's."""
    partial: bool = False
    """A body was read but the page says part is held back (schema.org ``isAccessibleForFree: false``): a teaser."""
    shortened: bool = False
    """The body was cut at the size bound (placeholder 256 KiB of the serialized event), between whole parts."""
    state: OpenName = "live"
    """Known: ``live``, ``withdrawn`` (the address answers 404 or 410 after it was read). Unknown: as ``live``."""
    rules: PreviewRules = PreviewRules()
    reader: OpenName
    """Known: ``browser``, ``http`` (a plain fetch: a README, a conversion of held evidence). Unknown: as ``http``."""
    reader_version: str = Field(min_length=1, max_length=64)
    extractor_version: str = Field(min_length=1, max_length=64)
    """What read it, so that a revision made only by an upgrade of either can be told apart."""
    read_at: Instant

    @property
    def readable(self) -> bool:
        return self.unreadable is None

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if self.unreadable is not None and any(isinstance(part, Passage) for part in self.body):
            raise ValueError("a page that could not be read has no passages")
        if any(since > self.revision for since in (self.title_since, *(each.since for each in self.source_titles))):
            raise ValueError("a title cannot be newer than the revision it is in")
        return self

    def subject(self) -> str:
        return self.item_id


@final
class ArticleDigest(EventPayload):
    """The digest layer. State: one article revision's facts, in wirehound's own checked lines, each verified against
    the passages it names. Key: ``itemId``, on ``digests``. Made once per ``ArticleRendered`` revision by the Digest
    desk; a digest older than the newest article of its item is dropped by its receivers."""

    event_type: ClassVar[EventType] = "news.article.digest.v1"
    event_topic: ClassVar[LogicalTopic] = "digests"
    item_id: ItemId
    seq: Seq
    revision: int = Field(ge=1)
    """The ``ArticleRendered.revision`` it was made from."""
    facts: tuple[Fact, ...] = ()
    withheld: OpenName | None = None
    """Why no fact was taken. Known: ``preview-rules`` (the page refuses a snippet), ``unreadable``, ``partial``.
    Unknown: as ``unreadable``. ``None``: the facts are all there were."""
    made_by: str = Field(min_length=1, max_length=128)
    """The pinned model of each role that answered (``digest=<model>;verify=<model>``): a change shows in the data."""

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if self.withheld is not None and self.facts:
            raise ValueError("a withheld digest has no facts")
        if len({fact.id for fact in self.facts}) != len(self.facts):
            raise ValueError("a fact id is used twice")
        return self

    def subject(self) -> str:
        return self.item_id


@final
class Basis(WireModel):
    """One member revision a story version was told from."""

    item_id: ItemId
    revision: int = Field(ge=1)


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
    """State: a story's current record. No outside text but checked lines, checked links and the publishers' captions
    and credits (typed as theirs). Key: ``storyId``, on ``stories``.

    v2 (v1 retired): ``summary`` became a :class:`~contracts.published.Summary` whose sentences cite facts, the story
    carries its pictures, and it may be told from all its members. M2 adds ``significance`` and ``momentum``.

    **Two counters.** ``version`` counts what is told: the headline, the summary and the pictures' set and order. It
    changes only when the gate finds a member adds, corrects, contradicts or retracts a fact, or shows a picture the
    story does not have. ``revision`` counts records: one more on every record, also when a member that repeats what is
    known joins (owner, 2026-12-19: "Quietly"). A receiver keeps the record with the highest ``revision`` and shows a
    story as changed only when ``version`` grew. **Attribution, not told:** ``members``, ``member_count``, each
    picture's ``carried_by`` and ``last_seen``."""

    event_type: ClassVar[EventType] = "news.story.changed.v2"
    event_topic: ClassVar[LogicalTopic] = "stories"
    story_id: StoryId
    version: int
    """Only grows, also when Story desk's database was restored to an earlier time: it counts in milliseconds of the
    clock (``story_desk.domain.story.next_version``). Compare it; read nothing else in it."""
    revision: int
    """Only grows, as ``version`` does (milliseconds of the clock); at least ``version``."""
    telling: OpenName = "lead"
    """How the words were made. Known: ``lead`` (from the lead's text, the 2.0 behaviour), ``synthetic`` (from every
    member's digest). Unknown: as ``synthetic``."""
    told_at: Instant
    """When this ``version`` was told."""
    follows: StoryId | None = None
    """The story this one moves on from."""
    headline: CheckedLine
    headline_cites: tuple[FactRef, ...] = ()
    """As :attr:`~contracts.published.CitedLine.cites`."""
    summary: Summary | None = None
    """``None`` when no member could be read, every member asks for no summary, or none was written."""
    lead: Lead
    lead_item_id: ItemId
    members: tuple[Member, ...] = Field(max_length=MAX_MEMBERS)
    """The earliest first, at most :data:`MAX_MEMBERS`; ``member_count`` counts all of them."""
    member_count: int = Field(ge=1)
    pictures: tuple[StoryPicture, ...] = Field(default=(), max_length=MAX_PICTURES)
    """Every distinct picture of its members, in the order fixed when this ``version`` was told. Empty: none, or every
    member asks for none."""
    basis: tuple[Basis, ...] = ()
    """The member revisions this ``version`` was told from; every :class:`~contracts.published.FactRef` it cites is in
    it. Story desk keeps every digest a live basis names."""
    first_seen: Instant
    last_seen: Instant

    @model_validator(mode="after")
    def _holds_together(self) -> Self:
        if self.revision < self.version:
            raise ValueError("a record's revision is at least its version")
        if self.member_count < len(self.members):
            raise ValueError("the member count counts every named member")
        held = {(each.item_id, each.revision) for each in self.basis}
        cited = [*self.headline_cites]
        if self.summary is not None:
            cited += [ref for line in self.summary.opening for ref in line.cites]
            cited += [ref for point in self.summary.key_points for ref in point.cites]
        if any((ref.item_id, ref.revision) not in held for ref in cited):
            raise ValueError("a cited fact is not in the basis")
        return self

    def subject(self) -> str:
        return str(self.story_id)


@final
class StoryGone(EventPayload):
    """State: a story that is no more, because it was merged into another. Key: ``storyId``, on ``stories``, where it
    replaces the story's last ``StoryChanged``: a receiver drops the story (the interest layer says ``gone``)."""

    event_type: ClassVar[EventType] = "news.story.gone.v1"
    event_topic: ClassVar[LogicalTopic] = "stories"
    story_id: StoryId
    revision: int
    """Greater than the story's last ``StoryChanged.revision``."""
    into: StoryId | None = None
    """The story that took its members; ``None`` when none did."""

    def subject(self) -> str:
        return str(self.story_id)


@final
class StoryJudged(EventPayload):
    """State: the Interest desk's verdict on a story's latest told version (IN1). Key: ``storyId``, on ``interest``
    (compacted). A receiver keeps the highest ``seq``; ``gone`` replaces the story's last verdict when it was merged
    away or is no more."""

    event_type: ClassVar[EventType] = "news.story.judged.v1"
    event_topic: ClassVar[LogicalTopic] = "interest"
    story_id: StoryId
    seq: int
    """Only grows per story, in milliseconds of the clock, as a story's ``version`` does."""
    outcome: Outcome | Literal["gone"]
    story_version: int
    profile_version: int = Field(ge=0)
    """``0``: no profile yet (every story kept)."""
    score: float = Field(default=0, ge=0, le=1)
    matched: tuple[str, ...] = ()
    reason: CheckedLine | None = None
    """``None`` only for ``gone``."""
    judged_at: Instant

    @model_validator(mode="after")
    def _reasoned(self) -> Self:
        if (self.reason is None) != (self.outcome == "gone"):
            raise ValueError("a kept or dropped story has a reason; a gone one has none")
        return self

    def subject(self) -> str:
        return str(self.story_id)
