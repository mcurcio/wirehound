"""Story desk's handlers and the questions they ask: an ``ItemSeen`` or ``ItemEvidence`` is held; an item whose newest
text is in no story is placed by what it says; one seen again moves its story's ``last_seen`` and publishes nothing.
Waiting placements resume on any item event, one at a time."""
