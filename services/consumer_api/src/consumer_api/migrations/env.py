from consumer_api.adapters.tables import ConsumerApiBase
from persistence.sqlalchemy.migrations import run_revisions

run_revisions(ConsumerApiBase.metadata)
