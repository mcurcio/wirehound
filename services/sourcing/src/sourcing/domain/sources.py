"""The source list's entries, and the one read each has in a period."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self, final
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, PositiveInt, StringConstraints, field_validator, model_validator

from contracts.ids import ExtractorName, ReadId, SourceId, Url
from contracts.internal.fetch import FeedRequest, ListingRequest
from persistence.ports import Trigger

type SourceKind = Literal["feed", "listing"]

type LinkRule = Literal["entry", "headline-link", "repo"]
"""Which link an entry's item keeps: ``entry`` the entry's own; ``headline-link`` the first one in the entry's text that
leaves the source's host, for a source whose entries link to a page of its own about each story; ``repo`` the entry's
own, when it is a ``github.com/<owner>/<name>`` page. What is read at a link is not the rule's
(``sourcing.domain.items.evidence_target``)."""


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
    """Read once in each period. One starts at every minute since the Unix epoch (UTC) that this divides."""
    max_age_days: PositiveInt = 7
    """An entry dated longer ago than this is no news: refused ``too-old``."""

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


def period_of(source: SourceConfig, now: datetime) -> datetime:
    """The start of the period ``now`` is in. The source is due while no read is recorded for it."""
    minutes = int(now.timestamp()) // 60
    return datetime.fromtimestamp((minutes - minutes % source.every_minutes) * 60, UTC)


def read_id_of(source_id: SourceId, period: datetime) -> ReadId:
    """``<sourceId>@YYYY-MM-DDTHH:MMZ``: of one source, in the order of the times the reads are for."""
    return ReadId(f"{source_id}@{period.astimezone(UTC):%Y-%m-%dT%H:%MZ}")


def next_read_of(source_id: SourceId) -> Trigger:
    """The waiting-work trigger "the next read of this source" (interfaces §3, ``WaitingWork``)."""
    return Trigger(f"next-read:{source_id}")


def fetch_of(source: SourceConfig) -> FeedRequest | ListingRequest:
    """The one fetch a read of ``source`` is."""
    if source.extractor is None:
        return FeedRequest(url=source.url)
    return ListingRequest(url=source.url, extractor=source.extractor)
