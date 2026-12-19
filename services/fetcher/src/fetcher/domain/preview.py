"""What a page asks not to be shown of it, from the directives it gives: the robots preview directives (the robots
``<meta>`` tag and the ``X-Robots-Tag`` header) and the TDM reservation (W3C TDMRep: its ``<meta>`` tag and header; its
``/.well-known/tdmrep.json`` file is not read, because that is another fetch). Pure: a parser hands it what the page
and its response say."""

from collections.abc import Sequence

from contracts.internal.fetch import PreviewRefusal


def refusals_of(robots: Sequence[str], tdm_reservation: Sequence[str]) -> tuple[PreviewRefusal, ...]:
    """Each refusal once, ``summary`` before ``picture``; empty when the page asks nothing.

    ``robots``: every robots directive list the page gave, as written: the ``content`` of each ``<meta name="robots">``
    and the value of each ``X-Robots-Tag`` header. A list that starts with a crawler's name (``googlebot: nosnippet``)
    is that crawler's and is skipped. Directives are comma-separated, in any letter case and spacing: ``nosnippet`` and
    ``max-snippet:0`` refuse the summary, ``max-image-preview:none`` the picture; any other directive, and a value that
    is no directive, refuse nothing. ``tdm_reservation``: the ``content`` of each ``<meta name="tdm-reservation">`` and
    the value of each ``tdm-reservation`` header; ``1`` (spaces around it ignored) refuses the summary."""
    raise NotImplementedError
