"""The address rule every connection and every redirect hop passes (tech §2, row 2)."""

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
    timeout_seconds: float = 30.0
    max_redirects: int = 5
