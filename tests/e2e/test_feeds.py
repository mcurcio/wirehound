"""A feed's items are entries of the feed this service gives, whether their pages can be read or not; and the Fetcher
outlives the pages that cost the most."""

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import feedparser
import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)

DAY = "https://news.example.com/2026/01/01"


def _entry(stack: "Stack", link: str) -> Any:
    entries = feedparser.parse(stack.feed().text).entries
    return next((entry for entry in entries if entry.link == link), None)


def test_an_article_that_cannot_be_read_is_an_entry_and_stays_that_one_once_it_can(stack: "Stack") -> None:
    failing = f"{DAY}/nestboxs-birdhouse-gives-back-its-smart-roof/"
    walled = f"{DAY}/tidepool-raises-24-5m-to-bring-weather-forecasts-to-aquariums/"
    stack.open_list("feed")
    stack.fail_page(failing.removeprefix("https://news.example.com"), times=1)
    _, first = stack.read("feed", "2026-01-01T00:00Z")
    items = {event.data["link"]: event.data["itemId"] for event in stack.tap.until(2, "items", readId=first)}

    before = stack.eventually(lambda: _entry(stack, failing), "an entry for an article that answered with an error")
    other = stack.eventually(lambda: _entry(stack, walled), "an entry for an article with nothing to read")
    assert before.title == "Nestbox\u2019s birdhouse gives back its smart roof"
    assert other.title == "Tidepool raises $24.5M to bring weather forecasts to aquariums"

    stack.read("feed", "2026-01-02T00:00Z")  # resumes the one that failed
    [evidence] = stack.tap.until(1, "items", "news.item.evidence.v1", itemId=items[failing], readable=True)
    assert evidence.data["revision"] == 2
    lead = {"url": failing, "publisher": "news.example.com", "readable": True}
    [story] = stack.tap.until(1, "stories", "news.story.changed.v1", leadItemId=items[failing], lead=lead)
    stack.until_caught_up("consumer-api")
    assert _entry(stack, failing).id == before.id
    told = stack.tap.on("stories", "news.story.changed.v1", leadItemId=items[failing])
    assert {event.data["storyId"] for event in told} == {story.data["storyId"]}
    assert _entry(stack, walled).id == other.id


@pytest.mark.parametrize("kinds", [("feed", "links"), ("article", "article")], ids=["large", "hostile"])
def test_two_of_the_worst_pages_at_once_do_not_end_the_fetcher(stack: "Stack", kinds: tuple[str, str]) -> None:
    """In the memory ``compose.yaml`` gives it: what it read of a page or that it gave one up, never out of memory."""
    fetches = [
        {"kind": "feed" if kind == "feed" else "article", "url": f"https://news.example.com/worst/{kind}"}
        for kind in kinds
    ]
    with ThreadPoolExecutor(len(fetches)) as at_once:
        answers = list(at_once.map(stack.fetch, fetches))
    assert [answer.status_code for answer in answers] == [200, 200]
    kills = stack.compose("exec", "-T", "fetcher", "grep", "^oom_kill ", "/sys/fs/cgroup/memory.events")
    peak = stack.compose("exec", "-T", "fetcher", "cat", "/sys/fs/cgroup/memory.peak")
    print(f"{kinds}: {[answer.json()['outcome'] for answer in answers]}, peak {int(peak) / 2**20:.0f} MB")
    assert kills.split() == ["oom_kill", "0"]
