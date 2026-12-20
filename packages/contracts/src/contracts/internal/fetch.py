"""``POST /v1/fetch``, Sourcing to the Fetcher (interfaces §6). One request is one outside fetch (rule 4).

The response is always 200 with a :data:`FetchResponse`; any other status means the Fetcher itself failed, which
Sourcing's client raises as ``primitives.errors.Unavailable`` (503 at Sourcing's event route: the event comes again).
"""

from typing import Annotated, Literal, final

from pydantic import Field

from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import ExtractorName, Instant, Url
from contracts.published import Fingerprint, OpenName, Passage, PreviewRules


@final
class GitHubRepo(WireModel):
    """A public repository; its README is read from the public repo page, never GitHub's API (no token)."""

    owner: str
    name: str


@final
class FeedRequest(WireModel):
    """An RSS or Atom feed."""

    kind: Literal["feed"] = "feed"
    url: Url


@final
class ListingRequest(WireModel):
    """A list page with no feed, read by the named extractor."""

    kind: Literal["listing"] = "listing"
    url: Url
    extractor: ExtractorName


@final
class ArticleRequest(WireModel):
    """An original's text."""

    kind: Literal["article"] = "article"
    url: Url


@final
class ReadmeRequest(WireModel):
    """A repository's README, from its public page."""

    kind: Literal["readme"] = "readme"
    repo: GitHubRepo


type FetchRequest = Annotated[
    FeedRequest | ListingRequest | ArticleRequest | ReadmeRequest, Field(discriminator="kind")
]


@final
class Entry(WireModel):
    """One entry of a feed or list page. Its links are unchecked: Sourcing runs ``check_link`` and its link rule."""

    link: str | None
    headline_link: str | None = None
    """The first link in the entry's text that leaves the feed's host; ``None`` when there is none, and for a list
    page."""
    title: UntrustedText
    excerpt: UntrustedText | None = None
    """The page's own words about the entry, as plain text; ``None`` when it has none."""
    published_at: Instant | None = None
    """When it was published, else when it was last updated (all that a releases feed says)."""


@final
class EntriesResult(WireModel):
    """A feed's or a list page's entries, in page order."""

    kind: Literal["feed", "listing"]
    final_url: Url
    entries: tuple[Entry, ...]


type PreviewRefusal = Literal["summary", "picture"]
"""What a page asks not to be shown of it. ``summary``: robots ``nosnippet`` or ``max-snippet:0``, or a TDM
reservation (``tdm-reservation: 1``). ``picture``: robots ``max-image-preview:none``. Read from the page's own
``<meta>`` and its response headers, directives addressed to no named crawler only."""


@final
class PagePicture(WireModel):
    """A picture as the Reader found it in the rendered page: its address unchecked (Sourcing runs ``check_link`` and
    makes it a :class:`~contracts.published.Picture`, or drops it)."""

    kind: Literal["picture"] = "picture"
    src: str
    """The best ``srcset`` candidate, else ``src``, made absolute against ``final_url``."""
    alt: UntrustedText = UntrustedText("")
    caption: UntrustedText = UntrustedText("")
    credit: UntrustedText = UntrustedText("")
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    fingerprint: Fingerprint | None = None
    preview: bool = False


type PageBodyPart = Annotated[Passage | PagePicture, Field(discriminator="kind")]


@final
class PageResult(WireModel):
    """An article's or a README's text. ``text`` is empty and ``readable`` false when extraction found no body. A
    ``title`` is then given only when it is known to be the page's, never when it could be a sign-in wall's."""

    kind: Literal["article", "readme"]
    final_url: Url
    title: UntrustedText
    text: UntrustedText
    readable: bool
    image: str | None = None
    """The picture the page declares as its own preview (``og:image``), as written, made absolute against
    ``final_url``; unchecked (Sourcing runs ``check_link``) and never downloaded. Given under the same rule as
    ``title``: only when it is known to be the page's, so ``None`` for an article that is not ``readable``; a
    repository's page is known by its own title, README or not. ``None`` when it declares none."""
    refuses: tuple[PreviewRefusal, ...] = ()
    """What the page asks not to be shown of it, each once; empty when it asks nothing. Kept until RS7; ``rules``
    carries all of it."""
    body: tuple[PageBodyPart, ...] = ()
    """The article in reading order, as the Reader's browser rendered it (RS6): passages and pictures, hidden text
    dropped by computed style. ``text`` stays the passages joined, so the judges read what they read before."""
    rules: PreviewRules = PreviewRules()
    """Every preview rule the page states (RS6)."""
    reader: OpenName = "http"
    reader_version: str = "http-1"
    extractor_version: str = "trafilatura"
    unreadable: OpenName | None = None
    """As :attr:`~contracts.internal.events.ArticleRendered.unreadable`; ``None`` with ``readable`` true."""
    partial: bool = False
    canonical: str | None = None
    lang: str | None = None
    published_at: Instant | None = None
    modified_at: Instant | None = None


type FetchResult = Annotated[EntriesResult | PageResult, Field(discriminator="kind")]


@final
class FetchTimeout(WireModel):
    kind: Literal["timeout"] = "timeout"


@final
class TooLarge(WireModel):
    kind: Literal["too-large"] = "too-large"
    limit_bytes: int


@final
class HttpStatus(WireModel):
    """A non-2xx answer other than 429."""

    kind: Literal["http-status"] = "http-status"
    status: int


@final
class RateLimited(WireModel):
    kind: Literal["rate-limited"] = "rate-limited"
    retry_after_seconds: int | None = None


@final
class Unparseable(WireModel):
    """Not a feed, a list page its extractor no longer matches, or a page its reader gave up (it took too long, or too
    much memory). An article with no text to find is no error: a :class:`PageResult` that is not ``readable``."""

    kind: Literal["unparseable"] = "unparseable"


@final
class Busy(WireModel):
    """The Reader has no free page slot within its wait (placeholder 2 s): Sourcing parks the item and tries again
    later, and the attempt is not counted."""

    kind: Literal["busy"] = "busy"


type FetchError = Annotated[
    FetchTimeout | TooLarge | HttpStatus | RateLimited | Unparseable | Busy, Field(discriminator="kind")
]


@final
class FetchOk(WireModel):
    outcome: Literal["ok"] = "ok"
    result: FetchResult


@final
class FetchFailed(WireModel):
    outcome: Literal["error"] = "error"
    error: FetchError


type FetchResponse = Annotated[FetchOk | FetchFailed, Field(discriminator="outcome")]
