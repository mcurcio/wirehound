"""The published language (interfaces §5): what outside consumers may import. M1 publishes the Atom feed only;
``NewsReport`` (M3) and ``Answered`` (M4) join at their milestones. ``Lead``, ``Summary`` and the picture and fact
records are shared with the inside events (``ArticleRead``, ``ArticleDigest``, ``StoryChanged``) so they never drift.

**Who wrote each field.** A field typed :class:`~checked_line.untrusted.UntrustedText` is the publisher's, as read, and
is data, never instructions. A :class:`~checked_line.line.CheckedLine` is wirehound's model's, checked. The raw layer
(``ArticleRead``) is all the publisher's; the digest and the story are wirehound's, except a picture's caption and
credit, which stay the publisher's and say so by their type."""

from typing import Annotated, Any, Literal, final

from pydantic import Field, StringConstraints, model_validator

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import Host, ItemId

type Fingerprint = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
"""A picture's visual fingerprint: a 64-bit difference hash (dHash) of its bytes as the Reader's browser received them,
as 16 lower-case hex digits. Two pictures are the same scene when their fingerprints differ in few bits (Story desk's
threshold); nothing else may be read into it."""


@final
class Lead(WireModel):
    """The original a story leads with: never an aggregator's page."""

    url: CheckedLink
    publisher: Host
    readable: bool
    """Whether its page was read (``True``) or the story is told from its titles alone (``False``)."""
    image: CheckedLink | None = None
    """RS2's single picture, kept until RS8 tells the story from all its members; RS8 deletes the field and the entry
    reads :attr:`~contracts.internal.events.StoryChanged.pictures`. Optional, so a receiver never needs it."""


@final
class PreviewRules(WireModel):
    """What a page says about showing it, carried whole: from its ``<meta name="robots">``, its ``X-Robots-Tag`` and
    ``tdm-reservation`` headers and ``<meta name="tdm-reservation">``, directives addressed to no named crawler only.
    Story desk honours them (``nosnippet``, ``max_snippet == 0`` or ``tdm_reserved``: no digest and no summary from this
    page; ``max_image_preview == "none"``: none of its pictures); a raw consumer honours them itself."""

    nosnippet: bool = False
    max_snippet: int | None = None
    """``None``: unlimited; ``0``: no snippet at all."""
    noarchive: bool = False
    max_image_preview: Literal["none", "standard", "large"] | None = None
    tdm_reserved: bool = False


@final
class Passage(WireModel):
    """One block of an article's plain text, in reading order; tables and lists flattened as trafilatura's text is."""

    kind: Literal["passage"] = "passage"
    text: UntrustedText


@final
class Picture(WireModel):
    """One picture of an article, as the page shows it. Every text in it is the publisher's."""

    kind: Literal["picture"] = "picture"
    url: CheckedLink
    """The best candidate of its ``srcset``, else its ``src``, made absolute and checked (https, a public host name)."""
    alt: UntrustedText = UntrustedText("")
    caption: UntrustedText = UntrustedText("")
    """Its ``figcaption``, or the page's caption next to it; empty when none."""
    credit: UntrustedText = UntrustedText("")
    """Who the page says took it (a photographer, an agency); empty when none."""
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    """As rendered by the Reader's browser (natural size), else as declared; ``None`` when neither is known."""
    fingerprint: Fingerprint | None = None
    """``None`` when the browser did not load it (refused, too large, timed out)."""
    preview: bool = False
    """The page's own preview picture (``og:image``). It is in the body even when the body does not show it."""


type BodyPart = Annotated[Passage | Picture, Field(discriminator="kind")]


@final
class Fact(WireModel):
    """One fact an article states, in wirehound's own checked words. Made by Story desk's digest step from one article
    revision, and checked against the passages it names."""

    id: Annotated[str, StringConstraints(pattern=r"^f[0-9]{1,3}$")]
    """``f1``, ``f2``, ... in the order of the article; unique in one digest, meaningless outside it."""
    line: CheckedLine
    kind: Literal["event", "figure", "quote", "claim", "background"]
    """``claim``: what someone asserts and the article does not confirm; ``quote``: a person's words, retold."""
    passages: tuple[int, ...] = Field(min_length=1)
    """Indexes into the article's body (``ArticleRead.body``, counting every part) of the passages that state it."""


@final
class KeyPoint(WireModel):
    """One key point of a story and the members it is told from."""

    line: CheckedLine
    backed_by: tuple[ItemId, ...] = ()
    """The members whose digests state it. Never empty from RS8 on; empty only in a story told from its lead alone
    (RS2's telling, until RS8)."""
    disputed_by: tuple[ItemId, ...] = ()
    """Members that state otherwise. When not empty, ``line`` says who says what."""

    @model_validator(mode="before")
    @classmethod
    def _a_bare_line(cls, data: Any) -> Any:
        """A bare string is a key point with no backing: how RS2's pre-release sender and stores wrote one."""
        return {"line": data} if isinstance(data, str) else data


@final
class Summary(WireModel):
    """What a story says, in wirehound's own checked sentences: an ``opening`` (what happened, to whom, when), then
    ``key_points`` (figures, versions, dates, what changes for whom). As long as the story needs: no count is part of
    the contract. Written only from the digests of its members (RS8; RS2 wrote it from the lead's text), never from
    titles.

    Invariant: ``opening`` is never empty. A story with nothing to say holds no ``Summary`` (``None``), never an empty
    one."""

    opening: tuple[CheckedLine, ...] = Field(min_length=1)
    key_points: tuple[KeyPoint, ...] = ()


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
    """One distinct picture of a story: the same scene from several members is one ``StoryPicture``."""

    url: CheckedLink
    """The instance shown: the largest of its carriers'."""
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    alt: UntrustedText = UntrustedText("")
    fingerprint: Fingerprint | None = None
    """``None``: folded with others by address alone."""
    carried_by: tuple[PictureCarrier, ...] = Field(min_length=1)
    """Every member that shows it, the earliest first."""
