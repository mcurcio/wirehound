"""The Fetcher client: ``POST /v1/fetch`` over httpx. Holds no credential (the Fetcher accepts none)."""

from typing import Final, Self

import httpx
from pydantic import TypeAdapter, ValidationError

from contracts.internal.fetch import (
    FetchError,
    FetchFailed,
    FetchOk,
    FetchRequest,
    FetchResponse,
    FetchResult,
    TooLarge,
)
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

_RESPONSE: Final[TypeAdapter[FetchOk | FetchFailed]] = TypeAdapter(FetchResponse)

MAX_ANSWER_BYTES: Final = 8 * 1024 * 1024
"""More than the Fetcher's answer about a page of its own default limit (5 MiB) can be. It is held in memory here, and
what is in it is a page's author's choice."""


class HttpFetcher:
    """Satisfies ``sourcing.ports.FetcherPort``. A non-200 answer, a refused connection or a timeout longer than
    the Fetcher's own bound raises ``primitives.errors.Unavailable("fetcher")``; an answer over
    :data:`MAX_ANSWER_BYTES` is ``too-large``, as the page is that it is about."""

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
            body = bytearray()
            async with self._client.stream(
                "POST",
                "/v1/fetch",
                content=request.model_dump_json(),
                # Unpacked: one that a proxy on the way had packed could be far over the limit below, once unpacked.
                headers={"content-type": "application/json", "accept-encoding": "identity"},
            ) as answer:
                if answer.status_code != httpx.codes.OK:
                    raise Unavailable("fetcher")
                async for piece in answer.aiter_raw():  # it was asked for unpacked
                    body += piece
                    if len(body) > MAX_ANSWER_BYTES:
                        return Err(TooLarge(limit_bytes=MAX_ANSWER_BYTES))
            response = _RESPONSE.validate_json(bytes(body))
        except (httpx.HTTPError, ValidationError) as error:
            raise Unavailable("fetcher") from error
        match response:
            case FetchOk(result=result):
                return Ok(result)
            case FetchFailed(error=refusal):
                return Err(refusal)
