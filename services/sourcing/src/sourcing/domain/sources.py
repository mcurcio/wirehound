"""The source list's entries and when each is due."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self, final
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, PositiveInt, StringConstraints, field_validator, model_validator

from contracts.ids import ExtractorName, ReadId, SourceId, Url
from contracts.internal.fetch import FeedRequest, ListingRequest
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

    id: Annotated[SourceId, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
    url: Url
    kind: SourceKind
    extractor: ExtractorName | None = None
    """Required for ``listing``; refused for ``feed``."""
    link: LinkRule
    every_minutes: PositiveInt
    """Due at each slot whose minutes since the Unix epoch divide by this (UTC)."""

    @field_validator("url")
    @classmethod
    def _absolute_web_address(cls, url: Url) -> Url:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("not an absolute http or https URL")
        return url

    @model_validator(mode="after")
    def _extractor_matches_kind(self) -> Self:
        if self.kind == "listing" and self.extractor is None:
            raise ValueError("a listing needs an extractor")
        if self.kind == "feed" and self.extractor is not None:
            raise ValueError("a feed takes no extractor")
        return self


def is_due(source: SourceConfig, slot: datetime) -> bool:
    """Whether ``source`` is read at ``slot`` (a whole UTC minute)."""
    return int(slot.timestamp()) // 60 % source.every_minutes == 0


def read_id_of(source_id: SourceId, slot: datetime) -> ReadId:
    """``<sourceId>@YYYY-MM-DDTHH:MMZ``."""
    return ReadId(f"{source_id}@{slot.astimezone(UTC):%Y-%m-%dT%H:%MZ}")


def next_read_of(source_id: SourceId) -> Trigger:
    """The waiting-work trigger "the next read of this source" (interfaces §3, ``WaitingWork``)."""
    return Trigger(f"next-read:{source_id}")


def fetch_of(source: SourceConfig) -> FeedRequest | ListingRequest:
    """The one fetch a read of ``source`` is."""
    if source.extractor is None:
        return FeedRequest(url=source.url)
    return ListingRequest(url=source.url, extractor=source.extractor)
