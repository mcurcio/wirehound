"""Forgetting old stored replies, run by the operator command ``<cli> prune-replies <service>``."""

from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import create_engine, delete, func

from persistence.sqlalchemy.tables import SharedTables


def prune_stored_replies(url: SecretStr, tables: SharedTables, *, older_than: timedelta) -> int:
    """Delete the replies stored more than ``older_than`` ago, by the database's clock; how many there were.

    An event whose reply is gone is handled anew if it comes again, so ``older_than`` has to exceed the time Kafka
    keeps the service's input topics: past that, no event can come again."""
    replies = tables.stored_replies
    engine = create_engine(url.get_secret_value(), hide_parameters=True)
    try:
        with engine.begin() as connection:
            old = delete(replies).where(replies.c.created_at < func.statement_timestamp() - older_than)
            return connection.execute(old).rowcount
    finally:
        engine.dispose()
