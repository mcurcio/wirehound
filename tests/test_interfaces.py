"""The interfaces commit's own guards: everything imports, the event vocabulary is total, every contract builds a
schema, and every declared route is where its slice page says."""

import importlib
import pkgutil
from typing import get_args

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from pydantic import TypeAdapter

import author_tools
import consumer_api
import contracts
import digest_desk
import events
import fetcher
import interest_desk
import launcher
import logins
import models
import observability
import persistence
import primitives
import sameness
import sourcing
import story_desk
from consumer_api.adapters.routes import router as consumer_router
from contracts.catalog import EVENT_PAYLOADS
from contracts.internal.fetch import FetchRequest, FetchResponse
from contracts.protocol import EventType, Handled, LogicalTopic, Never, NotNow, Unauthorized
from events.intake import router as intake_router
from fetcher.adapters.routes import router as fetch_router
from interest_desk.adapters.routes import router as author_router
from observability.http import router as observability_router

ROOTS = (
    primitives,
    contracts,
    observability,
    persistence,
    events,
    models,
    sameness,
    sourcing,
    fetcher,
    story_desk,
    consumer_api,
    interest_desk,
    author_tools,
    digest_desk,
    logins,
    launcher,
)


def _modules() -> list[str]:
    names: list[str] = []
    for root in ROOTS:
        names.append(root.__name__)
        names.extend(info.name for info in pkgutil.walk_packages(root.__path__, prefix=f"{root.__name__}."))
    return names


@pytest.mark.parametrize("name", _modules())
def test_every_module_imports(name: str) -> None:
    importlib.import_module(name)


def test_every_event_type_has_exactly_one_payload_model() -> None:
    declared = [payload.event_type for payload in EVENT_PAYLOADS]
    assert sorted(declared) == sorted(get_args(EventType.__value__))


def test_every_payload_names_a_topic() -> None:
    for payload in EVENT_PAYLOADS:
        assert payload.event_topic in get_args(LogicalTopic.__value__), payload


@pytest.mark.parametrize("payload", EVENT_PAYLOADS, ids=lambda p: p.event_type)
def test_every_payload_has_a_json_schema(payload: type) -> None:
    assert TypeAdapter(payload).json_schema()["type"] == "object"


@pytest.mark.parametrize("reply", [Handled, Unauthorized, NotNow, Never])
def test_every_reply_has_a_status(reply: type) -> None:
    assert "status" in TypeAdapter(reply).json_schema()["properties"]


def test_fetch_contract_schemas() -> None:
    assert TypeAdapter(FetchRequest).json_schema()["discriminator"]["propertyName"] == "kind"
    assert TypeAdapter(FetchResponse).json_schema()["discriminator"]["propertyName"] == "outcome"


def _published(*routers: APIRouter) -> set[str]:
    """The paths in the OpenAPI document; building it also proves every model in it has a schema."""
    app = FastAPI(docs_url=None, redoc_url=None)
    for router in routers:
        app.include_router(router)
    return set(app.openapi()["paths"])


def _routes(*routers: APIRouter) -> set[tuple[str, str]]:
    """The routers' (method, path) rows."""
    return {
        (method, route.path)
        for router in routers
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }


def test_the_openapi_document_names_only_what_a_caller_of_the_service_uses() -> None:
    assert _published(intake_router, observability_router) == set()
    assert _published(fetch_router, observability_router) == {"/v1/fetch"}
    assert _published(intake_router, consumer_router, observability_router) == {
        "/feed.atom",
        "/interest.atom",
        "/v1/stories",
        "/v1/stories/{story_id}",
    }
    assert _published(intake_router, author_router, observability_router) == {"/v1/profile", "/v1/feedback"}


def test_route_table_of_the_apps_with_an_event_route() -> None:
    assert _routes(intake_router, observability_router) == {
        ("POST", "/v1/events"),
        ("GET", "/metrics"),
        ("GET", "/healthz"),
    }


def test_route_table_of_the_fetcher() -> None:
    assert _routes(fetch_router, observability_router) == {
        ("POST", "/v1/fetch"),
        ("GET", "/metrics"),
        ("GET", "/healthz"),
    }


def test_route_table_of_the_consumer_api() -> None:
    assert _routes(intake_router, consumer_router, observability_router) == {
        ("POST", "/v1/events"),
        ("GET", "/feed.atom"),
        ("GET", "/interest.atom"),
        ("GET", "/v1/stories"),
        ("GET", "/v1/stories/{story_id}"),
        ("GET", "/metrics"),
        ("GET", "/healthz"),
    }


def test_route_table_of_the_interest_desk() -> None:
    assert _routes(intake_router, author_router, observability_router) == {
        ("POST", "/v1/events"),
        ("GET", "/v1/profile"),
        ("PUT", "/v1/profile"),
        ("POST", "/v1/feedback"),
        ("GET", "/v1/feedback"),
        ("GET", "/metrics"),
        ("GET", "/healthz"),
    }


def test_route_table_of_the_digest_desk() -> None:
    assert _routes(intake_router, observability_router) == {
        ("POST", "/v1/events"),
        ("GET", "/metrics"),
        ("GET", "/healthz"),
    }
