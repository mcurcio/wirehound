"""The published language (interfaces §5): what outside consumers may import. M1 publishes the Atom feed only;
``NewsReport`` (M3) and ``Answered`` (M4) join at their milestones. ``Lead`` and ``Summary`` are shared with the inside
``StoryChanged`` so the two never drift."""

from typing import final

from pydantic import Field

from checked_line.line import CheckedLine
from checked_line.link import CheckedLink
from contracts._wire import WireModel
from contracts.ids import Host


@final
class Lead(WireModel):
    """The original a story leads with: never an aggregator's page."""

    url: CheckedLink
    publisher: Host
    readable: bool
    """Whether its page was read (``True``) or the story is told from its titles alone (``False``)."""
    image: CheckedLink | None = None
    """Its preview picture, from the same reading as the story's words: the two change only together. ``None``: it
    declared none, the link was refused, or the page asks for no picture."""


@final
class Summary(WireModel):
    """What a story says, in wirehound's own checked sentences: an ``opening`` (what happened, to whom, when), then
    ``key_points`` (figures, versions, dates, what changes for whom). As long as the story needs: no count is part of
    the contract. Written only from the lead's own text, never from its titles.

    Invariant: ``opening`` is never empty. A story with nothing to say holds no ``Summary`` (``None``), never an empty
    one."""

    opening: tuple[CheckedLine, ...] = Field(min_length=1)
    key_points: tuple[CheckedLine, ...] = ()
