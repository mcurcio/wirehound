"""The Fetcher client: ``POST /v1/fetch`` over httpx. Holds no credential (the Fetcher accepts none)."""

import httpx

from contracts.internal.fetch import FetchError, FetchRequest, FetchResult
from primitives.result import Result


class HttpFetcher:
    """Satisfies ``sourcing.ports.FetcherPort``. A non-200 answer, a refused connection or a timeout longer than
    the Fetcher's own bound raises ``primitives.errors.Unavailable("fetcher")``."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        """``client`` carries the Fetcher's base URL and a timeout above the Fetcher's per-fetch bound."""
        raise NotImplementedError

    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        raise NotImplementedError
