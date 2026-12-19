"""What a page asks not to be shown of it, from the directives it gives: the robots preview directives (the robots
``<meta>`` tag and the ``X-Robots-Tag`` header) and the TDM reservation (W3C TDMRep: its ``<meta>`` tag and header; its
``/.well-known/tdmrep.json`` file is not read, because that is another fetch). Pure: a parser hands it what the page
and its response say."""

from collections.abc import Sequence
from typing import Final

from contracts.internal.fetch import PreviewRefusal

_WITH_A_VALUE: Final = frozenset({"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"})
"""The robots directives written ``name: value``. A list whose first item is so written under any other name names a
crawler."""


def refusals_of(robots: Sequence[str], tdm_reservation: Sequence[str]) -> tuple[PreviewRefusal, ...]:
    """Each refusal once, ``summary`` before ``picture``; empty when the page asks nothing.

    ``robots``: every robots directive list the page gave, as written: the ``content`` of each ``<meta name="robots">``
    and the value of each ``X-Robots-Tag`` header. A list that starts with a crawler's name (``googlebot: nosnippet``)
    is that crawler's and is skipped. Directives are comma-separated, in any letter case and spacing: ``nosnippet`` and
    ``max-snippet:0`` refuse the summary, ``max-image-preview:none`` the picture; any other directive, and a value that
    is no directive, refuse nothing. ``tdm_reservation``: the ``content`` of each ``<meta name="tdm-reservation">`` and
    the value of each ``tdm-reservation`` header; ``1`` (spaces around it ignored) refuses the summary."""
    asked = {refusal for each in robots for refusal in _robots_refusals(each)}
    if any(each.strip() == "1" for each in tdm_reservation):
        asked.add("summary")
    return tuple(refusal for refusal in ("summary", "picture") if refusal in asked)


def _robots_refusals(directives: str) -> set[PreviewRefusal]:
    said = [_directive(each) for each in directives.split(",")]
    if said and said[0][1] is not None and said[0][0] not in _WITH_A_VALUE:
        return set()  # a crawler's own
    refused: set[PreviewRefusal] = set()
    for name, value in said:
        if (name, value) == ("nosnippet", None) or (name == "max-snippet" and value == "0"):
            refused.add("summary")
        elif name == "max-image-preview" and value == "none":
            refused.add("picture")
    return refused


def _directive(written: str) -> tuple[str, str | None]:
    """Its name and value, lower case and without spaces; the value ``None`` when it is written without one."""
    name, colon, value = written.partition(":")
    return name.strip().lower(), "".join(value.split()).lower() if colon else None
