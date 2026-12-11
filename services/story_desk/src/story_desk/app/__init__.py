"""Story desk's handlers: an ``ItemSeen`` or ``ItemEvidence`` is held; once the item is ready it is placed; a held
item seen again moves its story's ``last_seen`` and publishes nothing. Waiting placements resume on any
item event."""
