"""The published language (interfaces §5): what outside consumers may import. M1 publishes the Atom feed only;
``NewsReport`` (M3) and ``Answered`` (M4) join at their milestones. ``Lead`` is shared with the inside
``StoryChanged`` so the two never drift."""

from typing import final

from checked_line.link import CheckedLink
from contracts._wire import WireModel
from contracts.ids import Host


@final
class Lead(WireModel):
    """The original a story leads with: never an aggregator's page."""

    url: CheckedLink
    publisher: Host
    readable: bool
