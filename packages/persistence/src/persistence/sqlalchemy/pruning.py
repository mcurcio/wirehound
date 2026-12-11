"""Forgetting old stored replies, run by the operator command ``<cli> prune-replies <service>``."""

from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import create_engine, delete, func

from persistence.sqlalchemy.tables import SharedTables


def prune_stored_replies(url: SecretStr, tables: SharedTables, *, older_than: timedelta) -> int:
    """Delete the replies stored more than ``older_than`` ago, by the database's clock; how many there were.

    An event whose reply is gone is handled anew if it comes again, and what its first handling sent on may be lost. So
    ``older_than`` has to exceed the time Kafka may keep an event of the service's input topics. That is not
    ``retention.ms`` alone: it counts from the newest event of a segment, which takes events for ``segment.ms``. By
    Kafka's defaults the two are 7 days each, so 14 together."""
    replies = tables.stored_replies
    engine = create_engine(url.get_secret_value(), hide_parameters=True)
    try:
        with engine.begin() as connection:
            old = delete(replies).where(replies.c.created_at < func.statement_timestamp() - older_than)
            return connection.execute(old).rowcount
    finally:
        engine.dispose()
