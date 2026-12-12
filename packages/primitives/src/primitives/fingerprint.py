"""Content fingerprints: one content, one fingerprint, wherever it is computed.

A judge version, a guide, an example set, a mechanics prompt, a story description and a candidate finder are each named
by the fingerprint of what they are made of, never by a number someone keeps (sameness system page, "Fingerprint")."""

from typing import Final, NewType

Fingerprint = NewType("Fingerprint", str)
"""``sha256:`` and 64 lower-case hex digits of SHA-256 over the content's bytes."""

FINGERPRINT_PATTERN: Final = r"^sha256:[0-9a-f]{64}$"
"""What a fingerprint looks like, for settings that take one (an install naming its judge version)."""


def fingerprint_of(content: bytes) -> Fingerprint:
    """The fingerprint of ``content``, exactly as given: no normalising of line ends, case or space."""
    raise NotImplementedError


def fingerprint_of_parts(*parts: str) -> Fingerprint:
    """The fingerprint of several named parts taken together, in order. Each part is length-prefixed before hashing,
    so ``("ab", "c")`` and ``("a", "bc")`` never share one. Used to name a whole made of parts that have their own
    fingerprints (a judge version: its guide and its example set) or settings (a candidate finder)."""
    raise NotImplementedError
