"""The Interest desk in the published stack: a story is kept before any profile, and a profile that wants none of it
drops it at the next tick; Consumer API's interest feed follows (IN1 criteria 9 and 10). Its source's name starts
``protocol-`` so that the tracer, which counts every other repository in the feed, leaves its story out."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)

COOKING = {"id": "cooking", "label": "Cooking", "about": "slow cooked bean stew recipes", "weight": 1}


def test_a_story_is_kept_before_any_profile_and_dropped_by_one_that_wants_none_of_it(stack: "Stack") -> None:
    stack.open_list("protocol-interest")
    _, read_id = stack.read("protocol-interest", "2026-01-01T00:00Z")
    item_id = stack.tap.until(1, "items", "news.item.seen.v1", readId=read_id)[0].data["itemId"]
    story_id = stack.tap.until(1, "stories", "news.story.changed.v2", leadItemId=item_id)[0].data["storyId"]

    first = stack.tap.until(1, "interest", "news.story.judged.v1", storyId=story_id)[0].data
    assert (first["outcome"], first["profileVersion"], first["reason"]) == ("kept", 0, "no profile yet")
    stack.until_caught_up("consumer-api")
    assert f"urn:uuid:{story_id}" in stack.interest_feed().text

    profile = {"basedOn": None, "interests": [COOKING], "keepAt": 1, "volume": 3}
    written = stack.write_profile(profile)
    assert written.json() == {"version": 1, "changes": ["volume-changed"], "dryRun": False}
    assert stack.write_profile(profile).status_code == 409
    # The same profile through the author's tools (IN2), and a change that needs approval named or refused.
    assert stack.tool("profile_get", {})["structuredContent"]["version"] == 1
    muted = {**profile, "basedOn": 1, "mutes": [{"id": "football", "label": "Football", "about": "football results"}]}
    refused = stack.tool("profile_set", {"draft": muted})
    assert refused["isError"] is True
    assert stack.tool("profile_set_gated", {"draft": muted, "changes": []})["isError"] is True
    assert stack.tool("profile_preview", {"draft": muted})["structuredContent"]["changes"] == ["mute-added"]

    # The next tick re-judges every story told in the last 72 hours.
    later = stack.tap.until(1, "interest", "news.story.judged.v1", seconds=120, storyId=story_id, profileVersion=1)
    assert (later[0].data["outcome"], later[0].data["seq"] > first["seq"]) == ("dropped", True)
    stack.until_caught_up("consumer-api")
    assert f"urn:uuid:{story_id}" not in stack.interest_feed().text
