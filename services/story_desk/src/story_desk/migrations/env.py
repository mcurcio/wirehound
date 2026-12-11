from persistence.sqlalchemy.migrations import run_revisions
from story_desk.adapters.tables import StoryDeskBase

run_revisions(StoryDeskBase.metadata)
