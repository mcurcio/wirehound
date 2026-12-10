"""``PageClient`` over httpx: redirects followed by hand so every hop is resolved and guarded.

The address guard is not here yet: S3 adds it. Until then the limits hold, and ``resolver`` and ``refused_cidrs`` are
taken but not used."""

import asyncio
from http.cookiejar import CookieJar, DefaultCookiePolicy
from ipaddress import IPv4Address, IPv6Address
from typing import Final

import httpx

from contracts.ids import Url
from contracts.internal.fetch import FetchError, FetchTimeout, HttpStatus, RateLimited, TooLarge, Unparseable
from fetcher.domain.guard import FetchLimits
from fetcher.ports import Page, Resolver
from primitives.result import Err, Ok, Result

_NO_CREDENTIALS: Final = httpx.Auth()
"""Adds nothing to a request. Passed to every one, because httpx otherwise turns a URL's user info into a header."""


class GuardedPageClient:
    """Satisfies ``fetcher.ports.PageClient``.

    ``FetchError`` has no kind for a site that cannot be reached at all (no such name, connection refused or cut, a
    bad certificate): those answer ``timeout`` too, the kind that says the site gave no answer. A redirect past the
    limit, or to nowhere, answers ``http-status`` with the redirect's own status."""

    def __init__(
        self, *, resolver: Resolver, limits: FetchLimits, user_agent: str, refused_cidrs: tuple[str, ...] = ()
    ) -> None:
        self._limits = limits
        self._client = httpx.AsyncClient(
            headers={"user-agent": user_agent},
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
        except (httpx.InvalidURL, httpx.UnsupportedProtocol, httpx.DecodingError):
            return Err(Unparseable())
        except (TimeoutError, httpx.TransportError):
            return Err(FetchTimeout())

    async def _follow(self, url: str, accept: str) -> Result[Page, FetchError]:
        hop = 0
        while True:
            request = self._client.stream("GET", url, headers={"accept": accept}, auth=_NO_CREDENTIALS)
            async with request as response:
                if response.is_success:
                    return await self._read(response)
                if response.next_request is None or hop == self._limits.max_redirects:
                    return Err(_refusal(response))
                url = str(response.next_request.url)
                hop += 1

    async def _read(self, response: httpx.Response) -> Result[Page, FetchError]:
        """The body, counted as it is decoded, so neither a long page nor a compressed one passes the cap."""
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > self._limits.max_bytes:
                return Err(TooLarge(limit_bytes=self._limits.max_bytes))
        content_type = response.headers.get("content-type", "")
        return Ok(Page(final_url=Url(str(response.url)), content_type=content_type, body=bytes(body)))

    async def aclose(self) -> None:
        await self._client.aclose()


def _refusal(response: httpx.Response) -> HttpStatus | RateLimited:
    if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
        return HttpStatus(status=response.status_code)
    wait = response.headers.get("retry-after", "")  # seconds, or a date: that one is left out
    return RateLimited(retry_after_seconds=int(wait) if wait.isascii() and wait.isdecimal() else None)


class SystemResolver:
    """Satisfies ``fetcher.ports.Resolver`` with the system resolver (``getaddrinfo``)."""

    async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]:
        raise NotImplementedError
