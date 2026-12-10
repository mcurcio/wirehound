"""Which entries of a read become items, and what each item's evidence fetch is."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, final

from checked_line.link import CheckedLink
from contracts.ids import Host, ItemId
from contracts.internal.events import ArticleTarget, ReadmeTarget
from contracts.internal.fetch import Entry
from sourcing.domain.sources import SourceConfig

type EntryRefusal = Literal["no-link", "link-refused", "aggregator-link", "not-a-repo"]
"""Counted per source (source health), never an event."""


@final
@dataclass(frozen=True, slots=True)
class AcceptedEntry:
    item_id: ItemId
    link: CheckedLink
    publisher: Host
    published_at: datetime | None


@final
@dataclass(frozen=True, slots=True)
class SightingPlan:
    """A read's entries split into items (page order, first of duplicates kept) and refusal counts."""

    accepted: tuple[AcceptedEntry, ...]
    refused: Mapping[EntryRefusal, int]


def plan_sightings(source: SourceConfig, entries: Sequence[Entry]) -> SightingPlan:
    """Apply ``check_link`` and the source's link rule to every entry."""
    raise NotImplementedError


def item_id_of(link: CheckedLink) -> ItemId:
    """Hex SHA-256 of the checked link's text."""
    raise NotImplementedError


def publisher_of(link: CheckedLink) -> Host:
    """The link's host, lower-case, ``www.`` stripped."""
    raise NotImplementedError


def evidence_target(source: SourceConfig, link: CheckedLink) -> ArticleTarget | ReadmeTarget:
    """``readme`` for the ``repo`` rule, else ``article``."""
    raise NotImplementedError
