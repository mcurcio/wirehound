"""The composed app over HTTP and a migrated Postgres, its settings, and the revisions against the mapped tables."""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from typing import Final
from uuid import UUID

import httpx
import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import SecretStr
from sqlalchemy import create_engine, select

import story_desk
from checked_line.line import check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId, StoryId
from contracts.internal.events import ItemSeen, Tick
from contracts.published import CitedLine, Lead, Summary
from persistence.ports import Actor, CommandCause
from persistence.sqlalchemy.database import connect
from persistence.sqlalchemy.migrations import upgrade_to_head
from persistence.sqlalchemy.uow import SqlUnitOfWork
from persistence.testing.postgres import fresh_database
from primitives.errors import UnusableFile
from primitives.result import Ok, Result
from primitives.system_clock import SystemClock
from sameness import files
from sameness.bundle import write_bundle
from sameness.readings import ReportReading, StoryDescription
from sameness.version import ExampleSet, Guide, JudgeVersion, VersionFingerprint
from story_desk.adapters.finder import FinderSettings
from story_desk.adapters.repositories import SqlStoryDeskScope
from story_desk.adapters.tables import JudgeVersionRow, StoryDeskBase, VersionInForceRow
from story_desk.domain.headline import NEXT_TICK
from story_desk.domain.story import Story
from story_desk.main import StoryDeskSettings, bundle_fingerprint, create_app
from story_desk.ports import ReadyItem

pytestmark = pytest.mark.anyio

MIGRATIONS = Path(story_desk.__file__).parent / "migrations"
NOW: Final = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
FINDER: Final = FinderSettings(embed_model="embed-1", limit=5, max_distance=0.35)
VERSION_GUIDE: Final = Guide("Same event, same news.").fingerprint


def _checked[T](result: Result[T, object]) -> T:
    assert isinstance(result, Ok)
    return result.value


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
            assert 'story_desk_items_to_place{age="old"} 1.0\n' in (await client.get("/metrics")).text
            tick = Tick(slot=SystemClock().now())
            headers = {"ce_type": tick.event_type, "ce_id": "01890000-0000-7000-8000-000000000003"}
            headers["ce_subject"] = tick.subject()
            answer = await client.post("/v1/events", headers=common | headers, content=tick.model_dump_json())
            assert (answer.status_code, answer.json()) == (200, {"status": 200, "emit": []})
            metrics = (await client.get("/metrics")).text
            assert (await client.get("/healthz")).status_code == 200
    assert "waiting_work_parked 1.0\n" in metrics, "nobody answered for the model"
    assert 'model_calls_total{call="embed",outcome="unanswered"}' in metrics
    assert 'story_desk_items_to_place{age="old"} 0.0\n' in metrics, "tried: it is parked"
    assert 'story_desk_items_without_story{age="old"} 1.0\n' in metrics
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


_STORY_HELD = (
    "INSERT INTO stories (story_id, version, description, lead_reading, headline, summary, lead, lead_item_id,"
    " first_seen, last_seen, created_at, created_by, updated_at, updated_by)"
    " VALUES (%s, 1, %s, %s, 'A headline', %s, %s, %s, now(), now(), now(), 'a test', now(), 'a test')"
)


async def test_what_a_story_and_held_evidence_said_before_is_read_in_the_new_shape(tmp_path: Path) -> None:
    """Revision 0003: three lines become the opening, none no summary (never an empty one, which could not be read
    back), and evidence held before has no picture and refuses nothing. Revision 0004: a story held before was told
    at its version, which is its revision too. Revision 0005: what waited for the next item event waits for a tick."""
    before = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, before, ignore=shutil.ignore_patterns("0003*", "0004*", "0005*", "0006*"))
    item = ItemId("ab" * 32)
    lead = Lead(url=_checked(check_link("https://example.com/a")), publisher=Host("example.com"), readable=True)
    reading = ReportReading(titles=(UntrustedText("A title"),), text=None, readable=False, seen=NOW)
    description = StoryDescription(subjects=(), happening=UntrustedText("It happened"), written_under=VERSION_GUIDE)
    said, silent = StoryId(UUID(int=1)), StoryId(UUID(int=2))
    lines = ["What happened", "To whom", "When"]
    with fresh_database() as url:
        upgrade_to_head(url, before)
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            for story_id, summary in ((said, lines), (silent, [])):
                fields = (description.model_dump_json(), reading.model_dump_json(), json.dumps(summary))
                connection.execute(_STORY_HELD, (story_id, *fields, lead.model_dump_json(), item))
            connection.execute(
                "INSERT INTO held_evidence (item_id, source_titles, title, title_since, text, readable, version,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES (%s, '[]', 'A title', 1, 'A text', true, 1, now(), 'a test', now(), 'a test')",
                (item,),
            )
            connection.execute(
                "INSERT INTO waiting_work (subject, reason, trigger, attempts, lost,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES ('x/1', 'judge-model-unavailable', 'any-item-event', 0, false,"
                " now(), 'a test', now(), 'a test')"
            )
        upgrade_to_head(url, MIGRATIONS)
        database = connect(url)
        units = SqlUnitOfWork[SqlStoryDeskScope](
            database, lambda session: SqlStoryDeskScope(session, waiting_max_attempts=2, finder=FINDER)
        )

        async def read(scope: SqlStoryDeskScope) -> tuple[Story | None, Story | None, ReadyItem | None]:
            sighting = ItemSeen(
                item_id=item,
                read_id=ReadId("a-source@2026-01-02T03:04Z"),
                link=lead.url,
                source_id=SourceId("a-source"),
                publisher=Host("example.com"),
                title=UntrustedText("A title"),
                sighted_at=NOW,
            )
            await scope.held.hold_sighting(sighting)
            ready = await scope.held.ready(item)
            return await scope.stories.get(said), await scope.stories.get(silent), ready

        look = Actor("story-desk", CommandCause("look"))
        told, untold, ready = await units.run(look, read)
        waits = await units.run(look, lambda scope: scope.waiting.oldest(NEXT_TICK))
        await database.dispose()
    assert waits is not None
    assert waits.subject == "x/1"
    assert told is not None
    assert untold is not None
    assert told.telling.words.summary == Summary(
        opening=tuple(CitedLine(line=_checked(check_line(UntrustedText(each)))) for each in lines)
    )
    assert untold.telling.words.summary is None
    assert (told.version, told.revision, told.told_at) == (1, 1, datetime(1970, 1, 1, 0, 0, 0, 1000, tzinfo=UTC))
    assert ready is not None
    assert (ready.evidence.image, ready.evidence.refuses) == (None, ())
