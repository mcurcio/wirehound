"""Sourcing's handlers: ``Tick`` → ``ReadDue`` per due source; ``ReadDue`` → one fetch, ``ItemSeen`` per accepted
entry and ``FetchDue`` per item that is new or back, plus resumed ``FetchDue`` for the source's parked items;
``FetchDue`` → one fetch, ``ItemEvidence`` when the address says something different, and parked waiting work when the
fetch failed."""
