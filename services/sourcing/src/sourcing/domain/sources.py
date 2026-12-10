"""The source list's entries and when each is due."""

from datetime import datetime
from typing import Literal, Self, final

from pydantic import BaseModel, ConfigDict, PositiveInt, model_validator

from contracts.ids import ExtractorName, ReadId, SourceId, Url
from persistence.ports import Trigger

type SourceKind = Literal["feed", "listing"]

type LinkRule = Literal["entry", "linked-article", "repo"]
"""Which link an entry's item keeps: ``entry`` the entry's link; ``linked-article`` the entry's link, refused when it
points back at the source's own host (an aggregator's discussion page); ``repo`` a ``github.com/<owner>/<name>``
link, whose text is the README."""


@final
class SourceConfig(BaseModel):
    """One source-list entry. The file adapter validates every entry at start; a bad one stops the start."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: SourceId
    url: Url
    kind: SourceKind
    extractor: ExtractorName | None = None
    """Required for ``listing``; refused for ``feed``."""
    link: LinkRule
    every_minutes: PositiveInt
    """Due at each slot whose minutes since the Unix epoch divide by this (UTC)."""

    @model_validator(mode="after")
    def _extractor_matches_kind(self) -> Self:
        raise NotImplementedError


def is_due(source: SourceConfig, slot: datetime) -> bool:
    """Whether ``source`` is read at ``slot`` (a whole UTC minute)."""
    raise NotImplementedError


def read_id_of(source_id: SourceId, slot: datetime) -> ReadId:
    """``<sourceId>@YYYY-MM-DDTHH:MMZ``."""
    raise NotImplementedError


def next_read_of(source_id: SourceId) -> Trigger:
    """The waiting-work trigger "the next read of this source" (interfaces §3, ``WaitingWork``)."""
    raise NotImplementedError
