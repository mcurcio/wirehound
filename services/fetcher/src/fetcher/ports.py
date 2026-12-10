"""Fetcher ports: the page client, name resolution, one parser per page shape, and where a parser runs."""

from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address
from typing import Protocol, final

from checked_line.untrusted import UntrustedText
from contracts.ids import Url
from contracts.internal.fetch import Entry, FetchError, Unparseable
from primitives.result import Result


@final
@dataclass(frozen=True, slots=True)
class Page:
    final_url: Url
    content_type: str
    body: bytes


class Resolver(Protocol):
    async def resolve(self, host: str) -> tuple[IPv4Address | IPv6Address, ...]:
        """Every address of ``host``; the client connects only to an address it checked (no rebinding)."""
        ...


class PageClient(Protocol):
    async def get(self, url: Url, *, accept: str) -> Result[Page, FetchError]:
        """GET with the size cap while streaming, and the limits; never sends cookies or credentials. From S3 the
        address guard holds on every hop."""
        ...


class EntriesParser(Protocol):
    """A feed parser or a list page's extractor."""

    def parse(self, page: Page) -> Result[tuple[Entry, ...], Unparseable]: ...


@final
@dataclass(frozen=True, slots=True)
class PageText:
    title: UntrustedText
    text: UntrustedText
    readable: bool


class TextExtractor(Protocol):
    """An article's or a README's main text."""

    def extract(self, page: Page) -> Result[PageText, Unparseable]: ...


class Isolation(Protocol):
    """Where a page's parser runs: apart from the app, because the page's author decides how long it takes."""

    async def run[T](self, read: Callable[[Page], Result[T, Unparseable]], page: Page) -> Result[T, Unparseable]:
        """``read(page)``; ``Unparseable`` too when it raises, crashes or takes longer than the limit."""
        ...
