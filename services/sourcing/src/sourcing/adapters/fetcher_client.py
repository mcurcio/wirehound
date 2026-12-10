"""The Fetcher client: ``POST /v1/fetch`` over httpx. Holds no credential (the Fetcher accepts none)."""

from typing import Final, Self

import httpx
from pydantic import TypeAdapter, ValidationError

from contracts.internal.fetch import FetchError, FetchFailed, FetchOk, FetchRequest, FetchResponse, FetchResult
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

_RESPONSE: Final[TypeAdapter[FetchOk | FetchFailed]] = TypeAdapter(FetchResponse)


class HttpFetcher:
    """Satisfies ``sourcing.ports.FetcherPort``. A non-200 answer, a refused connection or a timeout longer than
    the Fetcher's own bound raises ``primitives.errors.Unavailable("fetcher")``."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        """``client`` carries the Fetcher's base URL and a timeout above the Fetcher's per-fetch bound."""
        self._client = client

    @classmethod
    def at(cls, base_url: str, *, timeout_seconds: float) -> Self:
        """Over a client of its own, closed by :meth:`aclose`."""
        return cls(httpx.AsyncClient(base_url=base_url, timeout=timeout_seconds, trust_env=False))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch(self, request: FetchRequest) -> Result[FetchResult, FetchError]:
        try:
            answer = await self._client.post(
                "/v1/fetch", content=request.model_dump_json(), headers={"content-type": "application/json"}
            )
            if answer.status_code != httpx.codes.OK:
                raise Unavailable("fetcher")
            response = _RESPONSE.validate_json(answer.content)
        except (httpx.HTTPError, ValidationError) as error:
            raise Unavailable("fetcher") from error
        match response:
            case FetchOk(result=result):
                return Ok(result)
            case FetchFailed(error=refusal):
                return Err(refusal)
