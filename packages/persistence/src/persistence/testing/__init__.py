"""For tests only, the services' included: never imported by a running service.

* ``memory``: the ports over an in-memory database that commits and rolls back, with no library beneath.
* ``postgres``: a throwaway Postgres database (Testcontainers) for conformance tests of a real adapter."""
