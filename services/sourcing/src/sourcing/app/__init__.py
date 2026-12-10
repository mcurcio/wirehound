"""Sourcing's handlers: ``Tick`` → ``ReadDue`` per due source; ``ReadDue`` → one fetch, ``ItemSeen`` per accepted
entry and ``FetchDue`` per first sighting, plus resumed ``FetchDue`` for the source's parked items; ``FetchDue`` → one
fetch, ``ItemEvidence`` when the text changed, or parked waiting work."""
