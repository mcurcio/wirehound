"""Green-when 1 and 2: a tick becomes one feed entry per repository, and a second read changes none of them."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import feedparser
import pytest

from checked_line.line import check_line
from checked_line.untrusted import UntrustedText
from contracts.internal.events import Tick
from primitives.result import Ok

if TYPE_CHECKING:
    from tests.e2e.conftest import Event, Stack

pytestmark = pytest.mark.timeout(400)

EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
EVERY_MINUTES: Final = 29_000_000
"""As the stack's source list says of ``trending``."""
REPOSITORIES: Final = 25


def _entries(feed: str) -> dict[str, Any]:
    """The feed's entries by id, without the other tests' repositories (their owners are renamed)."""
    entries = feedparser.parse(feed).entries
    return {entry.id: entry for entry in entries if not entry.link.startswith("https://github.com/protocol-")}


def _shown(entries: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {entry_id: (entry.title, entry.link) for entry_id, entry in entries.items()}


def _fetches(stack: "Stack") -> dict[tuple[str, str], float]:
    """The Fetcher's own count of its calls, by kind and result."""
    return {
        (kind, result): stack.metric("fetcher", f'fetcher_fetches_total{{kind="{kind}",result="{result}"}}')
        for kind in ("listing", "readme")
        for result in ("ok", "timeout")
    }


def _made(after: dict[tuple[str, str], float], before: dict[tuple[str, str], float]) -> dict[tuple[str, str], float]:
    return {call: after[call] - before[call] for call in after if after[call] != before[call]}


def test_a_tick_becomes_the_feed_and_the_next_read_changes_no_entry(stack: "Stack") -> None:
    before = _fetches(stack)
    stack.emit(Tick(slot=EPOCH + timedelta(minutes=EVERY_MINUTES)))

    first = stack.tap.until(1, "reads", "news.read.due.v1", sourceId="trending")[0].data["readId"]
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
    assert stack.feed(if_none_match=answer.headers["etag"]).status_code == 304

    before = _fetches(stack)
    stack.emit(Tick(slot=EPOCH + timedelta(minutes=2 * EVERY_MINUTES)))
    reads = stack.tap.until(2, "reads", "news.read.due.v1", sourceId="trending")
    second = next(event.data["readId"] for event in reads if event.data["readId"] != first)
    assert len(stack.tap.until(REPOSITORIES, "items", "news.item.seen.v1", readId=second)) == REPOSITORIES

    def moved() -> dict[str, Any] | None:
        """Every entry's ``updated`` has moved: the whole second read has reached the view."""
        now = _entries(stack.feed().text)
        return now if all(now[key].updated > entry.updated for key, entry in entries.items()) else None

    assert _shown(stack.eventually(moved, "the second read in the feed")) == _shown(entries)
    assert _made(_fetches(stack), before) == {("listing", "ok"): 1}


def test_the_clock_ticks_by_itself(stack: "Stack") -> None:
    def ticked() -> "Event | None":
        ticks = stack.tap.on("reads", "news.tick.v1")
        return next((tick for tick in ticks if tick.headers["ce_source"] == "clock"), None)

    tick = stack.eventually(ticked, "a tick from the clock", seconds=90)
    slot = datetime.fromisoformat(tick.data["slot"])
    assert (slot.second, slot.microsecond) == (0, 0)
    assert abs(slot - datetime.fromisoformat(tick.headers["ce_time"])) < timedelta(seconds=30)
