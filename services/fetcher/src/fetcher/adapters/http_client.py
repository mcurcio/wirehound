"""``PageClient`` over httpx: redirects followed by hand so every hop is resolved and guarded."""

from ipaddress import IPv4Address, IPv6Address

from contracts.ids import Url
from contracts.internal.fetch import FetchError
from fetcher.domain.guard import FetchLimits
from fetcher.ports import Page, Resolver
from primitives.result import Result


class GuardedPageClient:
    def __init__(
        self, *, resolver: Resolver, limits: FetchLimits, user_agent: str, refused_cidrs: tuple[str, ...] = ()
    ) -> None:
        raise NotImplementedError

    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        raise NotImplementedError

    async def aclose(self) -> None:
        raise NotImplementedError


class SystemResolver:
    """Satisfies ``fetcher.ports.Resolver`` with the system resolver (``getaddrinfo``)."""

    async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]:
        raise NotImplementedError
