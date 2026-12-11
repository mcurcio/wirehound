"""The composed app over HTTP and a migrated Postgres, its settings, and the revisions against the mapped tables."""

from pathlib import Path
from secrets import token_urlsafe

import httpx
import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import SecretStr, ValidationError
from sqlalchemy import create_engine

import story_desk
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.testing.postgres import fresh_database
from story_desk.adapters.tables import StoryDeskBase
from story_desk.main import OtherEmbeddingModel, StoryDeskSettings, create_app

pytestmark = pytest.mark.anyio

MIGRATIONS = Path(story_desk.__file__).parent / "migrations"


def test_the_revisions_make_the_mapped_tables() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), StoryDeskBase.metadata) == []
        engine.dispose()


NOBODY_THERE = "http://127.0.0.1:9/v1"


def settings(url: SecretStr, **changes: object) -> StoryDeskSettings:
    given: dict[str, object] = {
        "database_url": url,
        "hop_token": SecretStr(token_urlsafe(24)),
        "model_base_url": NOBODY_THERE,
        "model_api_key": SecretStr("a key"),
        "judge_model": "judge-1",
        "embed_model": "embed-1",
    }
    return StoryDeskSettings(**given | changes)  # type: ignore[arg-type]


async def test_the_start_stops_at_vectors_of_another_model() -> None:
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            connection.execute(
                "INSERT INTO stories (story_id, version, headline, summary, lead, lead_item_id, versions, first_seen,"
                " last_seen, created_at, created_by, updated_at, updated_by)"
                " SELECT gen_random_uuid(), 1, 'x', '[]', '{}', 'x', '[]', now(), now(), now(), 'a test',"
                " now(), 'a test'"
            )
            connection.execute(
                "INSERT INTO story_vectors (story_id, vector, model, created_at, created_by, updated_at,"
                " updated_by) SELECT story_id, '[1,0]', 'embed-0', now(), 'a test', now(), 'a test' FROM stories"
            )
        app = create_app(settings(url))
        with pytest.raises(OtherEmbeddingModel, match=r"is embed-1, but .* from embed-0"):
            async with app.router.lifespan_context(app):
                pass
        app = create_app(settings(url, embed_model="embed-0"))
        async with app.router.lifespan_context(app):
            pass


def test_langfuse_needs_its_three_settings() -> None:
    url = SecretStr("postgresql+psycopg://nobody@localhost:1/none")
    with pytest.raises(ValidationError, match="needs STORY_DESK_LANGFUSE_HOST, STORY_DESK_LANGFUSE_SECRET_KEY"):
        settings(url, tracing="langfuse", langfuse_public_key="a public key")


async def test_the_app_takes_item_events_and_shows_its_metrics() -> None:
    token = token_urlsafe(24)
    item = "ab" * 32
    common = {"authorization": f"Bearer {token}", "x-hop-protocol": "v1", "ce_source": "sourcing"}
    common |= {"ce_subject": item, "ce_time": "2026-01-02T03:04:00Z"}
    sighting = {
        "itemId": item,
        "readId": "a-source@2026-01-02T03:04Z",
        "link": "https://example.com/a",
        "sourceId": "a-source",
        "publisher": "example.com",
        "title": "Ask @someone",
        "sightedAt": "2026-01-02T03:04:00Z",
    }
    evidence = {"itemId": item, "revision": 1, "title": "", "titleSince": 1, "text": ""}
    evidence |= {"readable": False, "sourceTitles": [{"sourceId": "a-source", "title": "Ask @someone", "since": 1}]}
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        app = create_app(settings(url, hop_token=SecretStr(token)))
        transport = httpx.ASGITransport(app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://app") as client,
        ):
            for number, (kind, body) in enumerate((("seen", sighting), ("evidence", evidence)), start=1):
                headers = {
                    "ce_type": f"news.item.{kind}.v1",
                    "ce_id": f"01890000-0000-7000-8000-00000000000{number}",
                }
                answer = await client.post("/v1/events", headers=common | headers, json=body)
                assert (answer.status_code, answer.json()) == (200, {"status": 200, "emit": []})
            metrics = (await client.get("/metrics")).text
            assert (await client.get("/healthz")).status_code == 200
    assert "waiting_work_parked 1.0\n" in metrics, "nobody answered for the model"
    assert 'model_calls_total{call="embed",outcome="unanswered"}' in metrics
    assert "story_desk_items_without_story 1.0\n" in metrics
    assert "story_desk_newest_story_timestamp_seconds 0.0\n" in metrics
    assert 'events_handled_total{outcome="handled",type="news.item.evidence.v1"}' in metrics
