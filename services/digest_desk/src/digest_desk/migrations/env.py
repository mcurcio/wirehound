from digest_desk.adapters.tables import DigestDeskBase
from persistence.sqlalchemy.migrations import run_revisions

run_revisions(DigestDeskBase.metadata)
