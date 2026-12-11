"""Which story a text belongs to, as far as plain code can say: the id of the story a text founds, and whether a newer
text of a held address is the first one read there or another one. No clock, no counter of our own: both rest on what is
in the events, so handling the same events again gives the same answers."""

from typing import Final, Literal
from uuid import UUID, uuid5

from contracts.ids import ItemId, StoryId

STORY_NAMESPACE: Final = UUID("a9cd0472-a9e4-4038-8c21-4f136be1a71f")
"""Never changes: every story's id is made in it."""

type TextArrival = Literal["held", "first-text", "another-text"]


def story_id_of(item_id: ItemId, revision: int) -> StoryId:
    """The id of the story founded by the text ``revision`` of an item (``ItemEvidence.revision``).

    The item alone would not do: a text that later changes for good founds a story of its own, at the same address. Nor
    would the text itself: an address can go back to an earlier text. An unreadable page (revision 0) and the first text
    read there count as one, because they are: the item is published at once by its title, its text comes when a
    later fetch succeeds, and a desk that only ever saw that text has to make the same story."""
    return StoryId(uuid5(STORY_NAMESPACE, f"{item_id}/{max(revision, 1)}"))


def text_arrival(held: int, arrived: int) -> TextArrival:
    """What the evidence ``arrived`` is to the story that holds the item's text ``held`` (both revisions).

    ``held``: nothing newer. ``first-text``: the story was made from a title alone and can now be read; the same story
    improves, and no judge is asked whether it is news. ``another-text``: the address says something else than what the
    story was made from; only this asks whether it is news, and news is a story of its own that follows the held
    one."""
    if arrived <= held:
        return "held"
    return "first-text" if held == 0 else "another-text"
