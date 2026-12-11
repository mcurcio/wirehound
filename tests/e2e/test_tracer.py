"""Green-when 1 and 2: a read becomes one feed entry per repository, and a second read changes not a byte."""

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import feedparser
import pytest

from checked_line.line import check_line
from checked_line.untrusted import UntrustedText
from primitives.result import Ok

if TYPE_CHECKING:
    from tests.e2e.conftest import Event, Stack

pytestmark = pytest.mark.timeout(400)

REPOSITORIES: Final = 25


def _entries(feed: str) -> dict[str, Any]:
    """The feed's entries by id, without the other tests' (their repositories' owners are renamed)."""
    entries = feedparser.parse(feed).entries
    return {entry.id: entry for entry in entries if re.match(r"https://github\.com/(?!protocol-)", entry.link)}


def _fetches(stack: "Stack") -> dict[tuple[str, str], float]:
    """The Fetcher's own count of its calls, by kind and result."""
    return {
        (kind, result): stack.metric("fetcher", f'fetcher_fetches_total{{kind="{kind}",result="{result}"}}')
        for kind in ("listing", "readme")
        for result in ("ok", "timeout")
    }


def _made(after: dict[tuple[str, str], float], before: dict[tuple[str, str], float]) -> dict[tuple[str, str], float]:
    return {call: after[call] - before[call] for call in after if after[call] != before[call]}


def test_a_read_becomes_the_feed_and_the_next_one_changes_nothing(stack: "Stack") -> None:
    stack.open_list("trending")
    before = _fetches(stack)
    _, first = stack.read("trending", "2026-01-01T00:00Z")
    seen = stack.tap.until(REPOSITORIES, "items", "news.item.seen.v1", readId=first)
    links = {event.data["link"] for event in seen}
    assert len(seen) == len(links) == REPOSITORIES

    def filled() -> dict[str, Any] | None:
        entries = _entries(stack.feed().text)
        return entries if len(entries) >= REPOSITORIES else None

    entries = stack.eventually(filled, "an entry for every repository")
    assert {entry.link for entry in entries.values()} == links
    assert len(entries) == REPOSITORIES
    for entry in entries.values():
        assert check_line(UntrustedText(entry.title)) == Ok(entry.title)
    assert _made(_fetches(stack), before) == {("listing", "ok"): 1, ("readme", "ok"): REPOSITORIES}

    answer = stack.feed()
    assert f'href="{stack.public_url}/feed.atom"' in answer.text
    assert stack.feed(if_none_match=answer.headers["etag"]).status_code == 304

    before = _fetches(stack)
    _, second = stack.read("trending", "2026-01-02T00:00Z")
    assert len(stack.tap.until(REPOSITORIES, "items", "news.item.seen.v1", readId=second)) == REPOSITORIES

    stack.until_caught_up("story-desk")
    stack.until_caught_up("consumer-api")  # so nothing of the second read is still on its way to the feed
    assert stack.feed().content == answer.content
    assert stack.feed(if_none_match=answer.headers["etag"]).status_code == 304
    assert _made(_fetches(stack), before) == {("listing", "ok"): 1}


def test_the_clock_ticks_by_itself(stack: "Stack") -> None:
    def ticked() -> "Event | None":
        ticks = stack.tap.on("reads", "news.tick.v1")
        return next((tick for tick in ticks if tick.headers["ce_source"] == "clock"), None)

    tick = stack.eventually(ticked, "a tick from the clock", seconds=90)
    slot = datetime.fromisoformat(tick.data["slot"])
    assert (slot.second, slot.microsecond) == (0, 0)
    assert abs(slot - datetime.fromisoformat(tick.headers["ce_time"])) < timedelta(seconds=30)
