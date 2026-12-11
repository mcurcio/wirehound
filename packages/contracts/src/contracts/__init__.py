"""The words services and consumers exchange. Pure data: Pydantic models, no I/O.

* ``contracts.protocol`` the protocol between a hop and an app (interfaces §2): envelope, reply, headers.
* ``contracts.published`` the published language outside consumers import (interfaces §5).
* ``contracts.internal`` inside event payloads and the Fetcher's call (interfaces §6-§7); never imported outside
  this repo.
* ``contracts.ids`` the identifiers all three share.
"""
