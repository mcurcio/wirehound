"""The composed app over HTTP and a migrated Postgres, its settings, and the revisions against the mapped tables."""

from pathlib import Path
from secrets import token_urlsafe

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import SecretStr
from sqlalchemy import create_engine, select

import story_desk
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.testing.postgres import fresh_database
from primitives.errors import UnusableFile
from sameness import files
from sameness.bundle import write_bundle
from sameness.version import ExampleSet, Guide, JudgeVersion, VersionFingerprint
from story_desk.adapters.tables import JudgeVersionRow, StoryDeskBase, VersionInForceRow
from story_desk.main import StoryDeskSettings, bundle_fingerprint, create_app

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


@pytest.mark.xfail(
    strict=True, raises=NotImplementedError, reason="app.failures.put_back is a sibling slice's, not S2.1's"
)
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


def _write(directory: Path, version: JudgeVersion) -> None:
    for name, content in write_bundle(version).items():
        (directory / name).write_bytes(content)


def test_the_shipped_default_bundle_is_the_version_it_names() -> None:
    with fresh_database() as url:
        assert settings(url).version().fingerprint == files.DEFAULT_VERSION


def test_a_bundle_and_its_version_go_together() -> None:
    with (
        fresh_database() as url,
        pytest.raises(ValueError, match="STORY_DESK_JUDGE_BUNDLE and STORY_DESK_JUDGE_VERSION"),
    ):
        settings(url, judge_bundle=Path("."))


def test_a_bundle_not_the_version_named_stops_the_start_naming_its_own_fingerprint(tmp_path: Path) -> None:
    version = JudgeVersion(Guide("Another guide."), ExampleSet(()))
    _write(tmp_path, version)
    assert bundle_fingerprint(tmp_path) == version.fingerprint
    named = VersionFingerprint(files.DEFAULT_VERSION)
    with fresh_database() as url, pytest.raises(UnusableFile) as refused:
        create_app(settings(url, judge_bundle=tmp_path, judge_version=named))
    assert str(tmp_path) in str(refused.value)
    assert f"its fingerprint is {version.fingerprint}" in str(refused.value)


async def test_each_start_archives_the_version_and_puts_it_in_force(tmp_path: Path) -> None:
    version = JudgeVersion(Guide("Another guide."), ExampleSet(()))
    _write(tmp_path, version)
    with fresh_database() as url:
        upgrade_to_head(url, MIGRATIONS)
        for given in ({}, {"judge_bundle": tmp_path, "judge_version": version.fingerprint}, {}):
            app = create_app(settings(url, **given))
            async with app.router.lifespan_context(app):
                pass
        engine = create_engine(url.get_secret_value())
        with engine.connect() as connection:
            archived = set(connection.scalars(select(JudgeVersionRow.fingerprint)))
            in_force = list(
                connection.scalars(select(VersionInForceRow.fingerprint).order_by(VersionInForceRow.position))
            )
            started_by = set(connection.scalars(select(VersionInForceRow.created_by)))
        engine.dispose()
    assert archived == {files.DEFAULT_VERSION, version.fingerprint}
    assert in_force == [files.DEFAULT_VERSION, version.fingerprint, files.DEFAULT_VERSION]
    assert started_by == {"story-desk/command:start"}
