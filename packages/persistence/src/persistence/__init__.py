"""All database work: ``ports`` (Protocols the app layer uses) and ``sqlalchemy`` (the one adapter).

Every record carries audit fields stamped once here from the transaction's :class:`ports.Actor`; no repository
writes them by hand."""
