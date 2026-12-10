"""The event route every app (but the Fetcher) takes events by, and what handlers implement.

* ``handler``: the two-phase handler shape (``prepare`` outside any transaction, ``apply`` inside one).
* ``emitter``: the only builder of ``OutgoingEvent``.
* ``intake``: ``POST /v1/events`` (token, hop version, envelope from headers, stored reply, subject lock, 401/503/422).
* ``replay``: answering ``ReplayRequested`` and the empty-copy ask (S4).
"""
