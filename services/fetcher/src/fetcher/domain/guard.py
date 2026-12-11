"""The limits of one fetch, and the address rule every connection and every redirect hop passes from S3 on (tech §2,
row 2): :func:`is_public_address` is not written yet, and nothing calls it."""

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address
from typing import final


def is_public_address(address: IPv4Address | IPv6Address) -> bool:
    """``False`` for private, loopback, link-local, multicast, reserved, unspecified, shared (100.64/10),
    IPv4-mapped/6to4/Teredo forms of those, and any extra CIDR the install lists (its cluster ranges)."""
    raise NotImplementedError


@final
@dataclass(frozen=True, slots=True)
class FetchLimits:
    """Bounds of one fetch (placeholders, measured at S1/S3)."""

    max_bytes: int = 5 * 1024 * 1024
    """Of the page, as it comes and unpacked, and of what is read out of it."""
    timeout_seconds: float = 30.0
    max_redirects: int = 5
    parse_seconds: float = 5.0
    """For reading the page once it is here, on top of ``timeout_seconds`` and its wait for a turn."""
    parse_memory_bytes: int = 384 * 1024 * 1024
    """For reading the page, the interpreter included. A page of ``max_bytes`` shaped like those we know takes up to
    about 250 MB. Holds on Linux only."""
