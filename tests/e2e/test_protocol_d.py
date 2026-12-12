"""Protocol test (d): the same event at once is one commit, and the same news at once is one story. Its events go
straight to ``items``, as Sourcing would send them; the model's stand-in judges them by the words of their titles."""

from datetime import UTC, datetime
from hashlib import sha256
from html import unescape
from typing import TYPE_CHECKING, Any, Final

import feedparser
import pytest

from checked_line.link import check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemEvidence, ItemSeen, SourceTitle
from primitives.result import Ok

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = [
    pytest.mark.timeout(400),
    pytest.mark.xfail(strict=True, run=False, reason="S2.1: Story desk places by the sameness judge"),
]

NOW: Final = datetime(2026, 1, 1, tzinfo=UTC)


def _item(source: str, name: str, title: str) -> tuple[ItemSeen, ItemEvidence]:
    """Both halves of one item, at an address the other tests know for another test's."""
    link = check_link(f"https://github.com/{source}/{name}")
    assert isinstance(link, Ok)
    item_id, source_id, said = ItemId(sha256(link.value.encode()).hexdigest()), SourceId(source), UntrustedText(title)
    seen = ItemSeen(
        item_id=item_id,
        read_id=ReadId(f"{source}@2026-01-01T00:00Z"),
        link=link.value,
        source_id=source_id,
        publisher=Host("github.com"),
        title=said,
        sighted_at=NOW,
    )
    evidence = ItemEvidence(
        item_id=item_id,
        revision=1,
        source_titles=(SourceTitle(source_id=source_id, title=said, since=1),),
        title=said,
        title_since=1,
        text=UntrustedText("What the page says."),
        readable=True,
    )
    return seen, evidence


def _stories(stack: "Stack", item: ItemSeen, count: int = 1) -> list[Any]:
    """The changes of stories that hold ``item``, once there are ``count``."""

    def holding() -> list[Any] | None:
        found = [
            event
            for event in stack.tap.on("stories", "news.story.changed.v1")
            if item.item_id in {member["itemId"] for member in event.data["members"]}
        ]
        return found if len(found) >= count else None

    return stack.eventually(holding, f"{count} changes of a story of {item.link}")


def _entry(stack: "Stack", story_id: str) -> Any:
    entries = feedparser.parse(stack.feed().text).entries
    return next((entry for entry in entries if entry.id == f"urn:uuid:{story_id}"), None)


def test_the_same_event_at_once_is_one_commit(stack: "Stack") -> None:
    seen, evidence = _item("protocol-d", "twice", "Nettlebrook orchestra finds a forgotten symphony")
    stack.emit(seen)
    headers = {
        "ce_id": "01890000-0000-7000-8000-0000000000d1",
        "ce_source": "sourcing",
        "ce_type": evidence.event_type,
        "ce_subject": evidence.subject(),
        "ce_time": NOW.isoformat(),
    }
    copies = 6  # each under a key of its own, so on every partition, and the hop sends several at once
    for copy in range(copies):
        stack.send("items", evidence.model_dump(mode="json"), key=f"copy-{copy}", headers=headers)
    sent = stack.tap.until(copies, "items", "news.item.evidence.v1", itemId=seen.item_id)
    assert len({event.partition for event in sent}) > 1

    _stories(stack, seen)
    stack.until_caught_up("story-desk")
    told = _stories(stack, seen)
    assert len({event.id for event in told}) == 1, "every copy was answered with the one stored reply"
    assert len({(event.data["storyId"], event.data["version"]) for event in told}) == 1


def test_the_same_news_at_once_is_one_story_and_what_follows_another(stack: "Stack") -> None:
    one = _item("protocol-d", "bridge", "Basalt shuts its harbour bridge for two years")
    other = _item("protocol-d-too", "bridge", "Basalt shuts its harbour bridge for two years!")
    for event in (one[0], other[0], one[1], other[1]):
        stack.emit(event)
    stack.until_caught_up("story-desk")
    (first, *_), (second, *_) = _stories(stack, one[0]), _stories(stack, other[0])
    story_id = first.data["storyId"]
    assert second.data["storyId"] == story_id

    links = {one[0].link, other[0].link}

    def both() -> Any:
        entry = _entry(stack, story_id)
        if entry is None:
            return None
        (folded_in,) = links - {entry.link}
        return entry if f">{folded_in}</a>" in entry.get("summary", "") else None

    entry = stack.eventually(both, "the feed's entry with both links")
    assert entry.link in links
    assert entry.link not in entry.summary, "the lead's own link is the entry's"

    later = _item("protocol-d", "reopens", "Basalt opens its harbour bridge after two years")
    for event in later:
        stack.emit(event)
    (founded, *_) = _stories(stack, later[0])
    assert founded.data["follows"] == story_id

    entry = stack.eventually(lambda: _entry(stack, founded.data["storyId"]), "the development's entry")
    assert f"Update to: {first.data['headline']}" in unescape(entry.summary)
    assert stack.metric("story-desk", 'model_calls_total{call="judge",outcome="ok"}') > 0
