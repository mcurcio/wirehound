"""Content fingerprints: one content, one fingerprint, wherever it is computed.

A judge version, a guide, an example set, a mechanics prompt, a story description and a candidate finder are each named
by the fingerprint of what they are made of, never by a number someone keeps."""

from hashlib import sha256
from typing import Final, NewType

Fingerprint = NewType("Fingerprint", str)
"""``sha256:`` and 64 lower-case hex digits of SHA-256 over the content's bytes."""

FINGERPRINT_PATTERN: Final = r"^sha256:[0-9a-f]{64}$"
"""What a fingerprint looks like, for settings that take one (an install naming its judge version)."""

_PREFIX: Final = "sha256:"
_SHORT: Final = 8
"""Hex digits in a fingerprint's short form."""


def fingerprint_of(content: bytes) -> Fingerprint:
    """The fingerprint of ``content``, exactly as given: no normalising of line ends, case or space."""
    return Fingerprint(f"sha256:{sha256(content).hexdigest()}")


def fingerprint_of_parts(*parts: str) -> Fingerprint:
    """The fingerprint of several named parts taken together, in order. Each part is length-prefixed before hashing,
    so ``("ab", "c")`` and ``("a", "bc")`` never share one. Used to name a whole made of parts that have their own
    fingerprints (a judge version: its guide and its example set) or settings (a candidate finder)."""
    framed = b"".join(len(encoded).to_bytes(8, "big") + encoded for encoded in (part.encode() for part in parts))
    return fingerprint_of(len(parts).to_bytes(8, "big") + framed)


def short_of(fingerprint: str) -> str:
    """The first eight hex digits of ``fingerprint``, for a name a person reads (a dataset's): never ``sha256:``."""
    return fingerprint.removeprefix(_PREFIX)[:_SHORT]
