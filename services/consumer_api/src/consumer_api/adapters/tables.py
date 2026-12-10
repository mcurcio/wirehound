"""Consumer API's tables (``consumer_api/migrations``), with audit columns: ``view_stories`` (story_id pk, version,
headline, lead, first/last seen) · ``feed_reads`` (consumer pk, last fetched; S4) · the shared tables."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class ConsumerApiBase(DeclarativeBase):
    metadata = MetaData()
