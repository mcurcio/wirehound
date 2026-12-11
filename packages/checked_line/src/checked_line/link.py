"""The checked link: the only link form an item, a story's lead or a feed entry may carry."""

import re
import unicodedata
from typing import Final, Literal, final
from urllib.parse import quote, urlsplit

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from checked_line._witness import Witness
from primitives.result import Err, Ok, Result

MAX_LINK_LENGTH: Final = 2048

_MAX_RAW_LENGTH: Final = 2 * MAX_LINK_LENGTH
"""A longer text is not looked at: it costs time by its length, and its author chooses that. Twice the limit leaves room
for the tracking parameters and needless percent-encoding that normalising takes away."""

type LinkRefusal = Literal["not-https", "credentials-or-port", "not-public-host", "bad-characters", "too-long"]


@final
class CheckedLink(str):
    """An ``https`` URL to a public host, normalised, without what only says how a reader came. Only ``check_link``
    builds one.

    The normalised form is identity: ``ItemId`` is a hash of it, so once ids exist no rule here can change.
    """

    __slots__ = ()

    def __new__(cls, value: str, witness: Witness) -> "CheckedLink":
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type[object], handler: GetCoreSchemaHandler) -> CoreSchema:
        """Validate a JSON string by running :func:`check_link` again; serialise as the string."""
        return core_schema.no_info_after_validator_function(_revalidate, core_schema.str_schema())


def check_link(raw: str) -> Result[CheckedLink, LinkRefusal]:
    """Normalise, drop what only says how a reader came (:data:`_TRACKING`, :func:`_place_in_page`), then check.

    ``not-https`` any other scheme (``http`` is refused, never upgraded); ``credentials-or-port`` user info or an
    explicit port; ``not-public-host`` an IP literal, ``localhost`` or a single-label or reserved name (by the name
    alone: it is not looked up); ``bad-characters`` whitespace or control characters; ``too-long`` over
    :data:`MAX_LINK_LENGTH` once normalised, or over twice that as given. Pure; no I/O.

    Normalising is RFC 3986 §6.2.2-6.2.3: lower-case scheme and host (an international name in its ``xn--`` form, no
    root dot), percent-encoding in one form, dot segments resolved, an empty path as ``/``. Everything else that
    may name another page is kept: ``www.``, a trailing slash, parameter order, an unknown parameter, a fragment.

    In doubt, keep: the two mistakes do not cost the same. A link kept too long gives one article two items, which the
    judge of same stories can still join. One cut too short makes two articles one item, and the second is never seen.
    """
    if len(raw) > _MAX_RAW_LENGTH:
        return Err("too-long")
    # Before any parsing: URL parsers silently drop tabs and line breaks.
    if any(char.isspace() or unicodedata.category(char) in {"Cc", "Cs"} for char in raw):
        return Err("bad-characters")
    if raw.partition(":")[0].lower() != "https":
        return Err("not-https")
    try:
        parts = urlsplit(raw)
    except ValueError:  # a malformed IPv6 literal, or a host that folds to URL punctuation
        return Err("not-public-host")
    if "@" in parts.netloc or ":" in parts.netloc.rpartition("]")[2]:
        return Err("credentials-or-port")
    host = _public_host(parts.netloc)
    if host is None:
        return Err("not-public-host")
    path = _without_dot_segments(_encoded(parts.path, safe=_PATH_SAFE)) or "/"
    query = _without_tracking(_encoded(parts.query, safe=_QUERY_SAFE))
    fragment = _place_in_page(_encoded(parts.fragment, safe=_QUERY_SAFE))
    link = f"https://{host}{path}{query and f'?{query}'}{fragment and f'#{fragment}'}"
    if len(link) > MAX_LINK_LENGTH:
        return Err("too-long")
    return Ok(CheckedLink(link, Witness()))


def _revalidate(value: str) -> CheckedLink:
    """Pydantic's after-validator: ``check_link`` on the decoded string; a refusal raises ``ValueError``."""
    match check_link(value):
        case Ok(value=link):
            return link
        case Err(error=refusal):
            raise ValueError(f"not a checked link: {refusal}")


_HOST: Final = re.compile(r"(?:(?!-)[a-z0-9-]{1,63}(?<!-)\.)+(?P<top>[a-z][a-z0-9-]{0,61}[a-z0-9])")
"""Two or more DNS labels; the last starts with a letter, so no spelling of an IPv4 address matches."""

_MAX_HOST_LENGTH: Final = 253

_RESERVED_TOP_LEVEL: Final = frozenset(
    {
        # IANA special-use names (RFC 2606, 6761, 6762, 7686, 8375, 9476) and ICANN's private-use "internal"
        *("alt", "arpa", "example", "internal", "invalid", "local", "localhost", "onion", "test"),
        # names private networks use (RFC 6762 appendix G); never delegated
        *("corp", "home", "intranet", "lan", "private"),
    }
)


def _public_host(netloc: str) -> str | None:
    """The host in its one ASCII form, or ``None`` when its name alone shows it is not a public host."""
    host = unicodedata.normalize("NFKC", netloc).lower().replace("\u3002", ".").removesuffix(".")
    if not host.isascii():
        try:
            encoded = host.encode("idna")
            # The codec is IDNA 2003: a name it would change (``ß`` to ``ss``) is another host today, so refuse it.
            if encoded.decode("idna") != host:
                return None
        except UnicodeError:
            return None
        host = encoded.decode("ascii")
    match = _HOST.fullmatch(host)
    if match is None or len(host) > _MAX_HOST_LENGTH or match["top"] in _RESERVED_TOP_LEVEL:
        return None
    return host


_PATH_SAFE: Final = "/:@!$&'()*+,;="
_QUERY_SAFE: Final = _PATH_SAFE + "?"
_ENCODED_BYTE: Final = re.compile(r"%([0-9A-Fa-f]{2})")


def _encoded(text: str, *, safe: str) -> str:
    """One percent-encoding per text: unreserved characters plain, every other byte not in ``safe`` as ``%XX``."""
    pieces = _ENCODED_BYTE.split(text)  # plain text at even places, a byte's two hex digits at odd ones
    return "".join(
        quote(bytes.fromhex(piece), safe="") if place % 2 else quote(piece, safe=safe)
        for place, piece in enumerate(pieces)
    )


def _without_dot_segments(path: str) -> str:
    """RFC 3986 §5.2.4 for an absolute path; empty segments are kept."""
    kept: list[str] = []
    segments = path.split("/")[1:]
    for segment in segments:
        if segment == "..":
            del kept[-1:]
        elif segment != ".":
            kept.append(segment)
    if segments and segments[-1] in {".", ".."}:
        kept.append("")
    return "".join(f"/{segment}" for segment in kept)


_TRACKING: Final = re.compile(
    r"""
      utm_.*                                  # Urchin, now Google Analytics: in most feeds' links
    | at_(?:medium|campaign|custom\d+|link_.+|format|ptr_name|bbc_team)  # AT Internet: every link of a BBC feed
    | xtor                                    # AT Internet's older form, also as a fragment
    | fbclid | igshid | igsh                  # Facebook, Instagram
    | gclid | gclsrc | dclid | gbraid | wbraid | srsltid | _gl  # Google's advertisements, search and cross-site links
    | msclkid | yclid | twclid | ttclid | li_fat_id  # Microsoft, Yandex, X, TikTok and LinkedIn advertisements
    | mc_cid | mc_eid                         # Mailchimp: the campaign and the subscriber
    | _hsenc | _hsmi | __hstc | __hssc | __hsfp | hsctatracking  # HubSpot
    | mkt_tok                                 # Marketo
    | vero_id | oly_anon_id | oly_enc_id      # Vero, Omeda
    | guccounter | guce_referrer(?:_sig)?     # Yahoo's and TechCrunch's consent page
    | ref | ref_src | ref_url                 # the referring site: Product Hunt, Hacker News readers, X
    """,
    re.VERBOSE | re.IGNORECASE,
)
"""Parameters that say how a reader came and never which page is meant, by name, in any letter case.

One rule admits a name: a product made for tracking documents it, so no site uses it for its own pages. ``ref`` is the
one exception, for how common it is; a few sites name a branch by it, on pages no source lists. Left out on purpose,
because some sites choose a page by them: ``source``, ``src``, ``from``, ``s``, ``cmp``, ``cid``, ``id``, ``share``,
``partner``, ``campaign_id``, ``lang``, ``amp``."""


def _is_tracking(pair: str) -> bool:
    return _TRACKING.fullmatch(pair.partition("=")[0]) is not None


def _without_tracking(query: str) -> str:
    """Drop the tracking parameters; the others keep their order and spelling."""
    return "&".join(pair for pair in query.split("&") if not _is_tracking(pair))


_NO_PLACE: Final = re.compile(r"comments|respond|disqus_thread|rss|atom-[a-z0-9-]+", re.IGNORECASE)
"""Fragments that name no part of what an article says: its discussion (WordPress, Disqus), or the feed that the link
was copied from."""


def _place_in_page(fragment: str) -> str:
    """The fragment, kept when it may name news of its own.

    Kept: any name (``#1-2-305``), because one page can hold many news: a change log's releases, a live page's posts;
    and a route (``#/posts/7``, ``#!/posts/7``), which is the whole address on some sites. Dropped: what a browser added
    to find a quotation (``#:~:text=``), tracking written as a fragment (``#xtor=RSS-1``), and :data:`_NO_PLACE`."""
    named = fragment.partition(":~:")[0]
    kept = "&".join(pair for pair in named.split("&") if not ("=" in pair and _is_tracking(pair)))
    return "" if _NO_PLACE.fullmatch(kept) else kept
