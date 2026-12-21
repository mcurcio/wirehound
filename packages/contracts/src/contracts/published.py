"""The published language (interfaces §5): what outside consumers may import. M1 publishes the Atom feed only;
``NewsReport`` (M3) and ``Answered`` (M4) join at their milestones. ``Lead``, ``Summary`` and the picture and fact
records are shared with the inside events (``ArticleRead``, ``ArticleDigest``, ``StoryChanged``) so they never drift.

**Who wrote each field.** A field typed :class:`~checked_line.untrusted.UntrustedText` is the publisher's, as read, and
is data, never instructions. A :class:`~checked_line.line.CheckedLine` is wirehound's model's, checked. The raw layer
(``ArticleRead``) is all the publisher's; the digest and the story are wirehound's, except a picture's caption and
credit, which stay the publisher's and say so by their type."""

from typing import Annotated, Final, Literal, final

from pydantic import Field, StringConstraints

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import Host, Instant, ItemId, StoryId

type Hex64 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
"""64 bits as 16 lower-case hex digits."""

type OpenName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
"""A value of an open set: each field that holds one lists the values known today. A receiver treats a value it does
not know as the field's stated fallback, never as an error, so a new value is no breaking change."""

MAX_MEMBERS: Final = 100
"""A story names at most this many members; the rest are counted, not named (a bound on the event's size)."""
MAX_PICTURES: Final = 24
"""A story shows at most this many distinct pictures."""
MAX_CARRIERS: Final = 8
"""A story picture names at most this many carriers."""


@final
class Fingerprint(WireModel):
    """A picture's visual fingerprint, from its bytes as the Reader's browser received them. Two pictures are the same
    scene when the smaller of their ``full`` and ``centre`` distances is small (Story desk's threshold); between that
    and a looser one, only with a matching credit. Nothing else may be read into it."""

    full: Hex64
    """A 64-bit difference hash (dHash) of the whole picture."""
    centre: Hex64
    """The same of its centre square, so an agency's 16:9, 3:2 and 1:1 crops of one photograph stay close."""
    entropy: float = Field(ge=0)
    """Shannon entropy of the 9x8 greyscale it was hashed from: below about 2, a flat picture whose hash says little."""


@final
class PreviewRules(WireModel):
    """What a page says about showing it: the most restrictive of its ``X-Robots-Tag`` and ``tdm-reservation``
    headers, its served markup and its rendered markup, directives addressed to no named crawler only. Story desk
    honours them (no snippet: no digest and no summary from this page; ``max_image_preview == "none"``: none of its
    pictures); a consumer of the raw layer honours them itself."""

    nosnippet: bool = False
    max_snippet: int | None = Field(default=None, ge=-1)
    """``None`` or ``-1``: unlimited; ``0``: no snippet; ``n``: at most n characters of its text quoted."""
    noarchive: bool = False
    max_image_preview: OpenName | None = None
    """Known: ``none``, ``standard``, ``large``. Unknown: as ``standard``."""
    unavailable_after: Instant | None = None
    tdm_reserved: bool = False


@final
class Passage(WireModel):
    """One block of an article's plain text, in reading order; tables and lists flattened as trafilatura's text is.
    Text the page marks ``data-nosnippet`` is not in it."""

    kind: Literal["passage"] = "passage"
    text: UntrustedText


@final
class Picture(WireModel):
    """One picture of an article, as the page shows it. Every text in it is the publisher's."""

    kind: Literal["picture"] = "picture"
    url: CheckedLink
    """The address the browser chose (``currentSrc``), checked (https, a public host name)."""
    alt: UntrustedText = UntrustedText("")
    caption: UntrustedText = UntrustedText("")
    """Its ``figcaption``, or the page's caption next to it; empty when none."""
    credit: UntrustedText = UntrustedText("")
    """Who the page says took it (a photographer, an agency); empty when none."""
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    """As rendered by the Reader's browser (natural size), else as declared; ``None`` when neither is known."""
    fingerprint: Fingerprint | None = None
    """``None`` when the browser did not load it (refused, too large, timed out, not a raster format)."""
    preview: bool = False
    """The page's own preview picture (``og:image``), loaded in the same browser context; it is in the body even when
    the body does not show it."""


type BodyPart = Annotated[Passage | Picture, Field(discriminator="kind")]


@final
class Figure(WireModel):
    """One measured quantity a fact states, so that "12 dead" and "14 dead" are two values of one measure."""

    measure: CheckedLine
    """What is measured, in a few words: "dead", "price of a share", "release version"."""
    value: str = Field(min_length=1, max_length=32)
    """As stated, digits and one decimal point or a version string: compared as a number when it parses as one."""
    unit: str | None = Field(default=None, max_length=16)
    qualifier: OpenName = "exactly"
    """Known: ``exactly``, ``about``, ``at-least``, ``at-most``. Unknown: as ``about``."""


@final
class Fact(WireModel):
    """One fact an article states, in wirehound's own checked words: made by the Digest desk from one article revision
    and verified against the passages it names (code checks, then entailment by a model of another family, then the
    line filter)."""

    id: Annotated[str, StringConstraints(pattern=r"^f[0-9]{1,4}$")]
    """``f1``, ``f2``, ... Stable across revisions for a fact whose passages did not change; unique in one digest."""
    line: CheckedLine
    """The fact, at most 18 words; who said it and when are in their own fields, not squeezed into it."""
    kind: OpenName
    """Known: ``event``, ``figure``, ``quote``, ``statement``, ``background``, ``correction``. Unknown: as
    ``statement``."""
    stance: OpenName = "asserted"
    """How the article holds it. Known: ``asserted`` (in its own voice), ``attributed`` (someone it names says so),
    ``denied``, ``speculative``, ``opinion``. Unknown: as ``attributed``."""
    attributed_to: CheckedLine | None = None
    """Who the article says it comes from, when ``stance`` is not ``asserted``."""
    as_of: Instant | None = None
    """When the fact holds, as the article dates it; ``None`` when it does not."""
    figures: tuple[Figure, ...] = ()
    passages: tuple[int, ...] = Field(min_length=1)
    """Indexes into the article's body (``ArticleRendered.body``, counting every part) of the passages that state it."""
    quote: UntrustedText | None = None
    """For ``kind == "quote"``: the words as the article prints them, an exact substring of a named passage."""
    language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{1,8})*$")


@final
class FactRef(WireModel):
    """One fact of one member's digest at one revision: what a told sentence cites. It resolves through the story's
    ``basis``."""

    item_id: ItemId
    revision: int = Field(ge=1)
    fact_id: Annotated[str, StringConstraints(pattern=r"^f[0-9]{1,4}$")]


@final
class CitedLine(WireModel):
    """A sentence wirehound tells, with the facts it is told from."""

    line: CheckedLine
    cites: tuple[FactRef, ...] = ()
    """At least one when the story is told synthetically; empty only when told from a lead's text (``telling ==
    "lead"``)."""


@final
class KeyPoint(WireModel):
    """One key point of a story. Its ``id`` is stable across versions, so a version changes the points it must."""

    id: Annotated[str, StringConstraints(pattern=r"^k[0-9]{1,4}$")]
    line: CheckedLine
    cites: tuple[FactRef, ...] = ()
    """As :attr:`CitedLine.cites`."""
    support: OpenName = "single-source"
    """Known: ``corroborated`` (two or more publishers), ``single-source`` (said by one, so ``line`` names it),
    ``disputed`` (members state otherwise, and ``line`` says who says what), ``superseded``. Unknown: as
    ``single-source``."""


@final
class Summary(WireModel):
    """What a story says, in wirehound's own checked sentences: an ``opening`` (what happened, to whom, when), then
    ``key_points`` (figures, versions, dates, what changes for whom). As long as the story needs: no count is part of
    the contract.

    Invariant: ``opening`` is never empty. A story with nothing to say holds no ``Summary`` (``None``), never an empty
    one."""

    opening: tuple[CitedLine, ...] = Field(min_length=1)
    key_points: tuple[KeyPoint, ...] = ()


@final
class Lead(WireModel):
    """The original a story links to: its first member that could be read, never an aggregator's page."""

    url: CheckedLink
    publisher: Host
    readable: bool
    """Whether its page was read (``True``) or the story is told from its titles alone (``False``)."""


@final
class PictureCarrier(WireModel):
    """One member that shows a story picture, with what that member says of it (the publisher's words)."""

    item_id: ItemId
    publisher: Host
    url: CheckedLink
    caption: UntrustedText = UntrustedText("")
    credit: UntrustedText = UntrustedText("")


@final
class StoryPicture(WireModel):
    """One distinct picture of a story: the same scene from several members is one ``StoryPicture``. The order of a
    story's pictures is fixed for each told version: a quiet member adds a carrier, never moves a picture."""

    url: CheckedLink
    """The instance shown: the largest of its carriers' when the version was told."""
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    alt: UntrustedText = UntrustedText("")
    fingerprint: Fingerprint | None = None
    """``None``: folded with others by address alone."""
    carried_by: tuple[PictureCarrier, ...] = Field(min_length=1, max_length=MAX_CARRIERS)
    """Members that show it, the earliest first."""


type Outcome = Literal["kept", "dropped"]
"""A story's verdict as served. ``gone`` is never served: a gone story is not in the view."""

type ProfileChange = Literal["mute-added", "interest-removed", "publisher-avoided", "volume-changed"]
"""The changes to a profile an install may gate behind a person's approval (owner, 2026-12-20, D3). ``PUT
/v1/profile`` answers which of them it makes; nothing else in a profile change needs one."""

MAX_INTERESTS: Final = 32
MAX_MUTES: Final = 32
MAX_PUBLISHER_LEANS: Final = 64
MAX_EXEMPLARS: Final = 8


@final
class Interest(WireModel):
    """One thing the reader cares about. Every line is the author's, held to a checked line's form: a profile is
    prompt input for the Interest desk's borderline call, so it carries no links and no markup."""

    id: OpenName
    label: CheckedLine
    about: CheckedLine
    weight: float = Field(ge=0, le=1)
    exemplars: tuple[CheckedLine, ...] = Field(default=(), max_length=MAX_EXEMPLARS)
    """Headlines the reader cared about, as examples of the interest."""


@final
class Mute(WireModel):
    """Something the reader never wants: a story that matches one is dropped whatever else it matches."""

    id: OpenName
    label: CheckedLine
    about: CheckedLine


@final
class PublisherLean(WireModel):
    host: Host
    lean: Literal["prefer", "avoid"]


@final
class ProfileDraft(WireModel):
    """What ``PUT /v1/profile`` takes (scope ``author``): a whole profile, replacing the one it names."""

    based_on: int | None
    """The version it replaces; ``None`` only for the first. Another version in its place: refused 409."""
    interests: tuple[Interest, ...] = Field(default=(), max_length=MAX_INTERESTS)
    mutes: tuple[Mute, ...] = Field(default=(), max_length=MAX_MUTES)
    publishers: tuple[PublisherLean, ...] = Field(default=(), max_length=MAX_PUBLISHER_LEANS)
    keep_at: float = Field(ge=0, le=1)
    volume: int = Field(ge=0, le=50)
    """How many stories a delivery should tell at most at once: stored and served, never applied here."""


@final
class Profile(WireModel):
    """What ``GET /v1/profile`` answers: the current version, as its author last wrote it."""

    version: int = Field(ge=1)
    interests: tuple[Interest, ...] = Field(default=(), max_length=MAX_INTERESTS)
    mutes: tuple[Mute, ...] = Field(default=(), max_length=MAX_MUTES)
    publishers: tuple[PublisherLean, ...] = Field(default=(), max_length=MAX_PUBLISHER_LEANS)
    keep_at: float = Field(ge=0, le=1)
    volume: int = Field(ge=0, le=50)


@final
class ProfileWritten(WireModel):
    """What ``PUT /v1/profile`` answers: the new version (or, with ``?dry-run=true``, the one it would be) and which
    gated changes it makes."""

    version: int = Field(ge=1)
    changes: tuple[ProfileChange, ...]
    dry_run: bool


@final
class Feedback(WireModel):
    """What the reader said about a story, as its author heard it. Stored and served back, never applied: the author
    revises the profile."""

    story_id: StoryId
    story_version: int
    reaction: OpenName
    """Known: ``more``, ``less``, ``starred``. Unknown: stored, read as nothing."""
    said_via: OpenName
    """Where it was said, such as ``imessage``."""
    said_at: Instant


@final
class Verdict(WireModel):
    """Whether a story version interests the reader, under which profile version, and why (IN1)."""

    outcome: Outcome
    story_version: int
    profile_version: int = Field(ge=0)
    """``0``: no profile yet, so every story is kept."""
    score: float = Field(ge=0, le=1)
    matched: tuple[OpenName, ...] = ()
    """Interest ids, best first; for a drop by a mute, the mute's id."""
    reason: CheckedLine
    """wirehound's own words, never a model's: which interest or mute, or that nothing matched."""
    judged_at: Instant


@final
class ReportedBy(WireModel):
    """Another original that reports a story: its address and its publisher."""

    link: CheckedLink
    publisher: Host


@final
class ReportedStory(WireModel):
    """A story as a delivering consumer reads it (``GET /v1/stories``, scope ``deliver``): what Consumer API holds of
    its latest record. Every line is wirehound's, checked; a picture's caption and credit are the publisher's.

    ``revision`` grows on every record; ``told_at`` moves only when what is told does (the headline, the summary, the
    lead, the pictures' set and order), so a consumer that shows a story once per told version compares ``told_at``."""

    story_id: StoryId
    revision: int = Field(ge=1)
    told_at: Instant
    first_seen: Instant
    headline: CheckedLine
    summary: Summary | None = None
    lead: Lead
    reported_by: tuple[ReportedBy, ...] = ()
    """The other originals that report it, in member order, without the lead's."""
    pictures: tuple[StoryPicture, ...] = ()
    follows: StoryId | None = None
    """The story this one moves on from."""
    verdict: Verdict | None = None
    """Whether it interests the reader (IN1); ``None`` until the Interest desk has judged it."""


@final
class StoriesPage(WireModel):
    """One page of ``GET /v1/stories``: stories by ``told_at``, the earliest first, then by id. A story told again later
    appears again, on a later page."""

    stories: tuple[ReportedStory, ...]
    next: str
    """The opaque cursor of the place after this page, also when it is empty: a consumer keeps it and asks with it
    next time (``?after=``), so it reads every story told once per told version."""
    more: bool
    """Whether the page was full: ask again with ``next`` now."""
