"""``PageClient`` over httpx, with redirects followed by hand: one hop at a time.

There is no address guard yet, so a page or a redirect can reach a private address. S3 adds it, on every hop; until
then the limits hold, ``resolver`` is not used, and the settings refuse ``refused_cidrs``."""

import asyncio
import re
import zlib
from http.cookiejar import CookieJar, DefaultCookiePolicy
from ipaddress import IPv4Address, IPv6Address
from typing import Final

import httpx

from contracts.ids import Url
from contracts.internal.fetch import FetchError, FetchTimeout, HttpStatus, RateLimited, TooLarge, Unparseable
from fetcher.domain.guard import FetchLimits
from fetcher.ports import Page, Resolver
from primitives.result import Err, Ok, Result

_HIGHEST_PORT: Final = 65535

_WAIT_SECONDS: Final = re.compile(r"[0-9]{1,9}")
"""``Retry-After`` as seconds. A longer number is no wait anybody means."""

_GZIP: Final = 16 + zlib.MAX_WBITS
"""``zlib``'s name for the gzip format."""

_NO_CREDENTIALS: Final = httpx.Auth()
"""Adds nothing to a request. Passed to every one, because httpx otherwise turns a URL's user info into a header."""


class GuardedPageClient:
    """Satisfies ``fetcher.ports.PageClient``.

    ``FetchError`` has no kind for a site that cannot be reached at all (no such name, connection refused or cut, a
    bad certificate): those answer ``timeout`` too, the kind that says the site gave no answer. A redirect past the
    limit, or to nowhere, answers ``http-status`` with the redirect's own status; one to a host or port that cannot be,
    a body packed in any way but the one asked for, and one that does not end where its packing does (cut short, or
    with more behind it), answer ``unparseable``."""

    def __init__(
        self, *, resolver: Resolver, limits: FetchLimits, user_agent: str, refused_cidrs: tuple[str, ...] = ()
    ) -> None:
        self._limits = limits
        self._client = httpx.AsyncClient(
            headers={"user-agent": user_agent, "accept-encoding": "gzip"},
            timeout=limits.timeout_seconds,
            follow_redirects=False,
            # A jar that takes no cookie, so none is ever sent back.
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
            # Nothing from the environment (proxies, ``.netrc``) but the operator's own certificate authorities.
            trust_env=False,
            verify=httpx.create_ssl_context(),
        )

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        try:
            async with asyncio.timeout(self._limits.timeout_seconds):  # the whole fetch, however slowly it drips
                return await self._follow(url, accept)
        except (httpx.InvalidURL, httpx.UnsupportedProtocol, ValueError, zlib.error):
            return Err(Unparseable())  # ``ValueError``: a host name IDNA refuses
        except (TimeoutError, httpx.TransportError):
            return Err(FetchTimeout())

    async def _follow(self, url: str, accept: str) -> Result[Page, FetchError]:
        hop = 0
        while True:
            if (httpx.URL(url).port or 0) > _HIGHEST_PORT:
                return Err(Unparseable())
            request = self._client.stream("GET", url, headers={"accept": accept}, auth=_NO_CREDENTIALS)
            async with request as response:
                if response.is_success:
                    return await self._read(response)
                if response.next_request is None or hop == self._limits.max_redirects:
                    return Err(_refusal(response))
                url = str(response.next_request.url)
                hop += 1

    async def _read(self, response: httpx.Response) -> Result[Page, FetchError]:
        """The body, unpacked here and never further than one byte past the cap: httpx would unpack a whole piece from
        the network first, and layer upon layer, so that a page of a kilobyte fills the memory."""
        packings = [each.strip().lower() for each in response.headers.get("content-encoding", "").split(",")]
        match [each for each in packings if each not in {"", "identity"}]:
            case []:
                unpack = None
            case ["gzip" | "x-gzip"]:
                unpack = zlib.decompressobj(wbits=_GZIP)
            case _:
                return Err(Unparseable())
        received, body = 0, bytearray()
        async for chunk in response.aiter_raw():
            received += len(chunk)
            body += chunk if unpack is None else unpack.decompress(chunk, self._limits.max_bytes + 1 - len(body))
            if unpack is not None and unpack.unused_data:
                return Err(Unparseable())  # zlib keeps whatever comes after the end, all of it
            if max(received, len(body)) > self._limits.max_bytes:
                return Err(TooLarge(limit_bytes=self._limits.max_bytes))
        if unpack is not None and received and not unpack.eof:
            return Err(Unparseable())  # cut short
        content_type = response.headers.get("content-type", "")
        return Ok(Page(final_url=Url(str(response.url)), content_type=content_type, body=bytes(body)))

    async def aclose(self) -> None:
        await self._client.aclose()


def _refusal(response: httpx.Response) -> HttpStatus | RateLimited:
    if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
        return HttpStatus(status=response.status_code)
    wait = response.headers.get("retry-after", "")  # seconds, or a date: that one is left out
    return RateLimited(retry_after_seconds=int(wait) if _WAIT_SECONDS.fullmatch(wait) else None)


class SystemResolver:
    """Satisfies ``fetcher.ports.Resolver`` with the system resolver (``getaddrinfo``)."""

    async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]:
        raise NotImplementedError
