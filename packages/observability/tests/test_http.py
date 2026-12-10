"""The two operator routes, and the tracer that records nothing."""

import httpx
import pytest
from fastapi import FastAPI
from prometheus_client import Gauge

from observability.http import refresh_on_scrape, router
from observability.off import OffTracer
from observability.port import Tracer

pytestmark = pytest.mark.anyio

READ = Gauge("test_read_at_scrape", "Set by a refresh")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app")


async def test_metrics_reads_its_sources_at_each_scrape() -> None:
    app = FastAPI()
    app.include_router(router)
    scrapes: list[str] = []

    async def first() -> None:
        scrapes.append("first")
        READ.set(len(scrapes))

    async def second() -> None:
        scrapes.append("second")

    refresh_on_scrape(app, first)
    refresh_on_scrape(app, second)
    async with _client(app) as client:
        assert "test_read_at_scrape 1.0\n" in (await client.get("/metrics")).text
        response = await client.get("/metrics")
    assert "test_read_at_scrape 3.0\n" in response.text
    assert response.headers["content-type"].startswith("text/plain")
    assert scrapes == ["first", "second"] * 2


async def test_healthz_answers_whatever_the_sources_say() -> None:
    app = FastAPI()
    app.include_router(router)

    async def broken() -> None:
        raise RuntimeError

    refresh_on_scrape(app, broken)
    async with _client(app) as client:
        assert (await client.get("/healthz")).status_code == 200


async def test_the_off_tracer_takes_every_call() -> None:
    tracer: Tracer = OffTracer()
    with tracer.span("event", traceparent=None, attributes={"type": "t"}) as span:
        span.set("count", 1)
        span.outcome("handled")
    with tracer.generation("judge", prompt="p", prompt_version="1", model="m") as generation:
        generation.usage(input_tokens=1, output_tokens=2)
        generation.outcome("ok")
