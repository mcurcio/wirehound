"""``POST /v1/fetch``, Sourcing to the Fetcher (interfaces §6). One request is one outside fetch (rule 4).

The response is always 200 with a :data:`FetchResponse`; any other status means the Fetcher itself failed, which
Sourcing's client raises as ``primitives.errors.Unavailable`` (503 at Sourcing's event route: the event comes again).
"""

from typing import Annotated, Literal, final

from pydantic import Field

from checked_line.untrusted import UntrustedText
from contracts._wire import WireModel
from contracts.ids import ExtractorName, Instant, Url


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
    """One entry of a feed or list page. ``link`` is unchecked: Sourcing runs ``check_link`` and its link rule."""

    link: str | None
    title: UntrustedText
    published_at: Instant | None = None


@final
class EntriesResult(WireModel):
    """A feed's or a list page's entries, in page order."""

    kind: Literal["feed", "listing"]
    final_url: Url
    entries: tuple[Entry, ...]


@final
class PageResult(WireModel):
    """An article's or a README's text. ``text`` is empty and ``readable`` false when extraction found no body."""

    kind: Literal["article", "readme"]
    final_url: Url
    title: UntrustedText
    text: UntrustedText
    readable: bool


type FetchResult = Annotated[EntriesResult | PageResult, Field(discriminator="kind")]


@final
class RefusedAddress(WireModel):
    """A private, loopback, link-local, reserved or cluster address, on redirect hop ``hop`` (0 = the first)."""

    kind: Literal["refused-address"] = "refused-address"
    hop: int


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
    """Not a feed, no extractable body, or a list page its extractor no longer matches."""

    kind: Literal["unparseable"] = "unparseable"


type FetchError = Annotated[
    RefusedAddress | FetchTimeout | TooLarge | HttpStatus | RateLimited | Unparseable, Field(discriminator="kind")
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
