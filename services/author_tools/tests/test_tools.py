"""Author tools against IN2's green criteria: a write with a gated change goes only through ``profile_set_gated``, and
one naming other changes stores nothing (1), each tool's
result is a published model (2), and the only secrets are its logins and its callers' token (3)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from author_tools.adapters.server import server
from author_tools.app.tools import AuthorTools, ChangesDiffer, NeedsApproval, NothingGated
from author_tools.main import MCP_PATH, AuthorToolsSettings, create_app
from author_tools.ports import Conflict
from checked_line.line import CheckedLine, check_line
from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, StoryId
from contracts.published import (
    Feedback,
    Interest,
    Lead,
    Mute,
    Profile,
    ProfileChange,
    ProfileDraft,
    ProfileWritten,
    ReportedStory,
    StoriesPage,
)
from primitives.result import Ok

pytestmark = pytest.mark.anyio

NOW: Final = datetime(2026, 12, 21, 12, tzinfo=UTC)
STORY: Final = StoryId(UUID("01890000-0000-7000-8000-000000000001"))


def line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


def story() -> ReportedStory:
    link = check_link("https://example.com/1")
    assert isinstance(link, Ok)
    return ReportedStory(
        story_id=STORY,
        revision=1,
        told_at=NOW,
        first_seen=NOW,
        headline=line("A robot walks"),
        lead=Lead(url=link.value, publisher=Host("example.com"), readable=True),
    )


ROBOTS: Final = Interest(id="robots", label=line("Robots"), about=line("robot news"), weight=1.0)
FOOTBALL: Final = Mute(id="football", label=line("Football"), about=line("football results"))


def draft(based_on: int | None = 1, **changes: Any) -> ProfileDraft:
    return ProfileDraft.model_validate(
        {"based_on": based_on, "interests": (ROBOTS,), "keep_at": 0.5, "volume": 5, **changes}
    )


@dataclass
class Fakes:
    """Both ports in memory; the desk names a mute added as the real one does, and nothing else."""

    profile: Profile | None = None
    said: list[Feedback] = field(default_factory=list)
    writes: list[tuple[ProfileDraft, bool]] = field(default_factory=list)

    async def page(self, *, after: str | None, since: datetime | None, kept: bool, limit: int) -> StoriesPage:
        return StoriesPage(stories=(story(),), next="n", more=False)

    async def story(self, story_id: StoryId) -> ReportedStory | None:
        return story() if story_id == STORY else None

    async def write(self, draft: ProfileDraft, *, dry_run: bool) -> ProfileWritten | Conflict:
        self.writes.append((draft, dry_run))
        held = self.profile
        if draft.based_on != (None if held is None else held.version):
            return Conflict(None if held is None else held.version)
        muted = {mute.id for mute in held.mutes} if held else set()
        changes: tuple[ProfileChange, ...] = (
            ("mute-added",) if any(mute.id not in muted for mute in draft.mutes) else ()
        )
        version = 1 if held is None else held.version + 1
        if not dry_run:
            self.profile = Profile.model_validate(draft.model_dump() | {"version": version})
        return ProfileWritten(version=version, changes=changes, dry_run=dry_run)

    async def record(self, feedback: Feedback) -> None:
        self.said.append(feedback)

    async def feedback(self, since: datetime) -> tuple[Feedback, ...]:
        return tuple(each for each in self.said if each.said_at >= since)

    async def profile_now(self) -> Profile | None:
        return self.profile


class Desk:
    def __init__(self, fakes: Fakes) -> None:
        self.profile = fakes.profile_now
        self.write = fakes.write
        self.record = fakes.record
        self.feedback = fakes.feedback


def tools(fakes: Fakes) -> AuthorTools:
    return AuthorTools(fakes, Desk(fakes))


def held() -> Fakes:
    return Fakes(profile=Profile(version=1, interests=(ROBOTS,), keep_at=0.5, volume=5))


async def test_profile_set_stores_a_write_with_no_gated_change() -> None:
    fakes = held()
    done = await tools(fakes).profile_set(draft(keep_at=0.6))
    assert isinstance(done, ProfileWritten)
    assert [dry for _, dry in fakes.writes] == [True, False]


async def test_profile_set_refuses_a_gated_change_and_stores_nothing() -> None:  # criterion 1
    fakes = held()
    assert await tools(fakes).profile_set(draft(mutes=(FOOTBALL,))) == NeedsApproval(made=("mute-added",))
    assert [dry for _, dry in fakes.writes] == [True]
    assert fakes.profile is not None
    assert fakes.profile.version == 1


async def test_profile_set_gated_naming_other_changes_stores_nothing() -> None:  # criterion 1
    fakes = held()
    refused = await tools(fakes).profile_set_gated(draft(mutes=(FOOTBALL,)), [])
    assert refused == ChangesDiffer(named=(), made=("mute-added",))
    assert [dry for _, dry in fakes.writes] == [True]
    assert fakes.profile is not None
    assert fakes.profile.version == 1


async def test_profile_set_gated_refuses_a_write_with_no_gated_change() -> None:
    """Else a gated call could carry an ungated write, and a person be asked about nothing."""
    fakes = held()
    assert await tools(fakes).profile_set_gated(draft(keep_at=0.6), []) == NothingGated()
    assert await tools(fakes).profile_set_gated(draft(keep_at=0.6), ["mute-added"]) == ChangesDiffer(
        named=("mute-added",), made=()
    )
    assert fakes.profile is not None
    assert fakes.profile.version == 1


@pytest.mark.parametrize(
    ("named", "stored"),
    [(["mute-added"], True), (["mute-added", "mute-added"], False), (["mute-added", "volume-changed"], False)],
    ids=["same", "repeated", "more"],
)
async def test_profile_set_gated_stores_only_with_exactly_the_changes_it_makes(
    named: Sequence[ProfileChange], stored: bool
) -> None:
    fakes = held()
    done = await tools(fakes).profile_set_gated(draft(mutes=(FOOTBALL,)), named)
    assert isinstance(done, ProfileWritten) is stored
    assert fakes.profile is not None
    assert fakes.profile.version == (2 if stored else 1)


async def test_profile_set_on_an_old_version_is_a_conflict() -> None:
    assert await tools(held()).profile_set(draft(based_on=None)) == Conflict(1)
    assert await tools(held()).profile_set_gated(draft(based_on=None), []) == Conflict(1)


async def test_stories_list_refuses_both_places_and_a_limit_past_its_bound() -> None:
    with pytest.raises(ValueError, match="not both"):
        await tools(held()).stories_list(after="n", since=NOW, kept=False, limit=5)
    with pytest.raises(ValueError, match="limit"):
        await tools(held()).stories_list(after=None, since=None, kept=False, limit=101)


# --- The MCP face


async def call(fakes: Fakes, name: str, arguments: dict[str, Any]) -> Any:
    result = await server(tools(fakes)).call_tool(name, arguments)
    return getattr(result, "structured_content", None)


async def test_every_tool_is_listed_with_its_schemas() -> None:
    listed = {tool.name: tool for tool in await server(tools(held())).list_tools()}
    assert set(listed) == {
        "stories_list",
        "story_get",
        "profile_get",
        "profile_preview",
        "profile_set",
        "profile_set_gated",
        "feedback_record",
        "feedback_list",
    }
    assert "outside content" in (listed["stories_list"].description or "")
    # The one tool an install gates whole, and the only one hinted destructive.
    destructive = {name for name, tool in listed.items() if tool.annotations and tool.annotations.destructive_hint}
    assert destructive == {"profile_set_gated"}


async def test_each_tools_result_is_a_published_model() -> None:  # criterion 2
    fakes = held()
    StoriesPage.model_validate(await call(fakes, "stories_list", {"kept": True}))
    ReportedStory.model_validate(await call(fakes, "story_get", {"story_id": str(STORY)}))
    Profile.model_validate(await call(fakes, "profile_get", {}))
    body = draft(mutes=(FOOTBALL,)).model_dump(mode="json", by_alias=True)
    preview = ProfileWritten.model_validate(await call(fakes, "profile_preview", {"draft": body}))
    assert preview.changes == ("mute-added",)
    written = await call(fakes, "profile_set_gated", {"draft": body, "changes": ["mute-added"]})
    assert ProfileWritten.model_validate(written).version == 2
    plain = draft(based_on=2, mutes=(FOOTBALL,), keep_at=0.6).model_dump(mode="json", by_alias=True)
    assert ProfileWritten.model_validate(await call(fakes, "profile_set", {"draft": plain})).version == 3
    said = Feedback(story_id=STORY, story_version=1, reaction="more", said_via="imessage", said_at=NOW)
    await call(fakes, "feedback_record", {"feedback": said.model_dump(mode="json", by_alias=True)})
    listed = await call(fakes, "feedback_list", {"since": (NOW - timedelta(1)).isoformat()})
    assert [Feedback.model_validate(each) for each in listed["result"]] == [said]


async def test_a_refusal_is_a_tool_error_in_wirehounds_words() -> None:
    body = draft(mutes=(FOOTBALL,)).model_dump(mode="json", by_alias=True)
    with pytest.raises(ToolError, match="makes these changes, not the ones named: mute-added"):
        await server(tools(held())).call_tool("profile_set_gated", {"draft": body, "changes": []})
    with pytest.raises(ToolError, match="need approval: mute-added; use profile_set_gated"):
        await server(tools(held())).call_tool("profile_set", {"draft": body})
    plain = draft(keep_at=0.6).model_dump(mode="json", by_alias=True)
    with pytest.raises(ToolError, match="no change that needs approval; use profile_set"):
        await server(tools(held())).call_tool("profile_set_gated", {"draft": plain, "changes": []})
    with pytest.raises(ToolError, match="no such story"):
        await server(tools(held())).call_tool("story_get", {"story_id": str(UUID(int=9))})
    with pytest.raises(ToolError, match="no profile yet"):
        await server(tools(Fakes())).call_tool("profile_get", {})


# --- The app


SETTINGS: Final = {
    "token": "a-token",
    "stories_url": "http://consumer-api.invalid",
    "stories_user": "hermes",
    "stories_password": "p1",
    "desk_url": "http://interest-desk.invalid",
    "desk_user": "hermes",
    "desk_password": "p2",
}


def test_its_settings_hold_no_secret_but_its_logins_and_its_callers_token() -> None:  # criterion 3
    secrets = {name for name, each in AuthorToolsSettings.model_fields.items() if "Secret" in str(each.annotation)}
    assert secrets == {"token", "stories_password", "desk_password"}


INITIALIZE: Final = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}
ACCEPT: Final = {"accept": "application/json, text/event-stream"}


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "a-token"], ids=["none", "wrong", "not-bearer"])
def test_mcp_needs_the_callers_token(authorization: str | None) -> None:
    app = create_app(AuthorToolsSettings.model_validate(SETTINGS))
    headers = ACCEPT | ({} if authorization is None else {"authorization": authorization})
    with TestClient(app) as client:
        assert client.post(MCP_PATH, json=INITIALIZE, headers=headers).status_code == 401
        assert client.get("/healthz").status_code == 200


def test_mcp_answers_a_caller_with_the_token() -> None:
    app = create_app(AuthorToolsSettings.model_validate(SETTINGS))
    with TestClient(app) as client:
        answer = client.post(MCP_PATH, json=INITIALIZE, headers=ACCEPT | {"authorization": "Bearer a-token"})
    assert answer.status_code == 200
    assert answer.json()["result"]["serverInfo"]["name"] == "wirehound"
