"""All database work: ``ports`` (Protocols the app layer uses) and ``sqlalchemy`` (the one adapter);
``testing`` holds the in-memory ports and the throwaway Postgres every service's tests share.

Every record carries audit fields stamped once here from the transaction's :class:`ports.Actor`; no repository
writes them by hand."""
