"""A feed's items are entries of the feed this service gives, whether their pages can be read or not; and the Fetcher
outlives the pages that cost the most."""

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import escape
from typing import TYPE_CHECKING, Any

import feedparser
import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)

DAY = "https://news.example.com/2026/01/01"
SENT_AT_ONCE = 24
"""The hop's ``checkpoint_limit`` for each of the 3 partitions that ``compose.yaml`` makes."""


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
    stack.until_caught_up("story-desk")
    stack.until_caught_up("consumer-api")  # whatever the text led to is in the feed by now
    assert _entry(stack, failing).id == before.id
    told = stack.tap.on("stories", "news.story.changed.v2", leadItemId=items[failing])
    assert len({event.data["storyId"] for event in told}) == 1
    [opening] = [line["line"] for line in told[-1].data["summary"]["opening"]]  # the stub's: the text's first words
    read = _entry(stack, failing)
    assert read.summary == opening, "the summary is the opening alone"
    shown = read.content[0].value
    assert f"<p>{escape(opening)}</p>" in shown, "the entry shows the summary"
    # feedparser sanitises the HTML it shows (attributes reordered, referrerpolicy dropped): the address is what counts
    assert re.search(r'<img [^>]*src="https://news\.example\.com/pictures/last-quarry\.jpg"', shown), "its picture"
    assert "<p>Summarised from the original at news.example.com.</p>" in shown

    unread = _entry(stack, walled)
    assert unread.id == other.id
    assert "<img" not in unread.content[0].value, "a page with nothing to read gives no picture"
    assert "could not be read; this entry is from its titles only." in unread.content[0].value


@pytest.mark.parametrize("kinds", [("article",), ("links", "feed", "answer")], ids=["hostile", "large"])
def test_as_many_of_the_worst_pages_as_the_hop_sends_do_not_fill_the_fetchers_memory(
    stack: "Stack", kinds: tuple[str, ...]
) -> None:
    """In what ``compose.yaml`` gives it, with every place for a request taken: two pages being read, the others held.
    Each is answered: what was read of it, that it was given up, or 503 for one too many."""
    fetches = [
        {"kind": "article" if kind in {"article", "links"} else "feed", "url": f"https://news.example.com/worst/{kind}"}
        for kind in (kinds * SENT_AT_ONCE)[:SENT_AT_ONCE]
    ]
    with ThreadPoolExecutor(SENT_AT_ONCE) as at_once:
        answers = list(at_once.map(stack.fetch, fetches))
    outcomes = Counter(answer.json()["outcome"] if answer.is_success else answer.status_code for answer in answers)

    def memory(figure: str) -> str:
        return stack.compose("exec", "-T", "fetcher", "cat", f"/sys/fs/cgroup/memory.{figure}")

    peak, limit = int(memory("peak")), int(memory("max"))
    print(f"{kinds}: {dict(outcomes)}, peak {peak >> 20} MB of {limit >> 20}")
    assert set(outcomes) <= {"ok", "error", 503}
    assert outcomes[503] > 0, "every place was taken"
    assert "oom_kill 0" in memory("events").splitlines()
    assert limit - peak > 100 * 2**20
