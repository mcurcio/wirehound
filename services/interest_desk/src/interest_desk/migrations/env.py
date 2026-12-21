from interest_desk.adapters.tables import InterestDeskBase
from persistence.sqlalchemy.migrations import run_revisions

run_revisions(InterestDeskBase.metadata)
