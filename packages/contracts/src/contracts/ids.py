"""Identifiers. Each is a distinct type, so a story id is never passed where an item id is expected."""

from typing import Literal, NewType
from uuid import UUID

from pydantic import AwareDatetime

type Instant = AwareDatetime
"""A timezone-aware instant; naive datetimes are refused on the wire."""

EventId = NewType("EventId", UUID)
"""An envelope's id: UUIDv7, the key of the stored reply (interfaces §2 rule 2). Never an effect's key."""

StoryId = NewType("StoryId", UUID)
"""UUIDv5 made by Story desk from the item that founded the story (``story_desk.domain.identity``); stable for good.
Which of two items founds a story they share depends on which was handled first, so a desk that has lost its stories
reads them back from ``stories``: it cannot make them again."""

ItemId = NewType("ItemId", str)
"""Lower-case hex SHA-256 of the item's checked (normalised) link: the address, for good. What the address says can
change: ``ItemEvidence.revision`` counts that."""

SourceId = NewType("SourceId", str)
"""A source-list entry's id: ``[a-z0-9][a-z0-9-]{0,62}``."""

ReadId = NewType("ReadId", str)
"""``<sourceId>@<time>``, the time the read is for as ``YYYY-MM-DDTHH:MMZ``: the natural key of one read (a doubled tick
reads once). A source's read ids sort in the order of its reads, whichever was answered first."""

Host = NewType("Host", str)
"""A publisher's host name, lower-case, from a checked link (``www.`` stripped)."""

ConsumerName = NewType("ConsumerName", str)
"""The name a consumer credential carries; never a request parameter."""

Url = NewType("Url", str)
"""An absolute URL as configured or received; unchecked."""

type ExtractorName = Literal["github-trending"]
"""The Fetcher's list-page readers. Grows with code: a new extractor is a new member and its implementation."""
