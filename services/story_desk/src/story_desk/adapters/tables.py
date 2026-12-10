"""Story desk's tables (``story_desk/migrations``), all with audit columns: ``held_sightings`` ((item_id, read_id)
pk) · ``held_evidence`` (item_id pk, revision) · ``stories`` (story_id pk, version, headline, lead, first/last seen)
· ``members`` (item_id pk, story_id) · ``story_vectors`` (story_id pk, vector, model) and ``index_mark`` (S2) · the
shared tables."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class StoryDeskBase(DeclarativeBase):
    metadata = MetaData()
