"""The titles of an item, as its news goes by them and as the judge reads them."""

from typing import TYPE_CHECKING

from checked_line.pruning import readable
from story_desk.ports import ReadyItem

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Kit


def test_the_judge_reads_no_empty_title_of_an_unreadable_revision(kit: "Kit") -> None:
    unread = kit.evidence("a", "Harbor DB 3.1 released", readable=False)
    item = ReadyItem.of([kit.seen("a")], [unread])
    assert item is not None
    assert not readable(item.evidence.title), "the page that could not be read saved an empty title"

    titles = item.reading().titles
    assert all(readable(title) for title in titles)
    assert titles[0].untrusted_str() == readable(item.title), "the judge reads first the title the news goes by"
