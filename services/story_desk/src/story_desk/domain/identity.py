"""Which story an item belongs to, as far as plain code can say: the id of the story it founds, and whether what its
address says now is the first text read there or something else. No clock, no counter of our own: both rest on what is
in the events and on which story holds the item."""

from typing import Final, Literal
from uuid import UUID, uuid5

from contracts.ids import ItemId, StoryId
from contracts.internal.events import ItemEvidence, Member

STORY_NAMESPACE: Final = UUID("a9cd0472-a9e4-4038-8c21-4f136be1a71f")
"""Never changes: every story's id is made in it."""

type TextArrival = Literal["held", "first-text", "another-text"]


def story_id_of(item_id: ItemId, revision: int, *, held: bool) -> StoryId:
    """The id of the story an item founds with what its address says at ``revision``; ``held``: a story holds the item
    already.

    An item's first story has one id, whatever founded it. Events of one item are handled side by side, and an item can
    wait until a newer text has replaced the one it came with, so which revision founds that story is a matter of
    timing: in the id, the same events would make another story the next time. Only a later story, of an address that
    changed for good, is named by its revision as well."""
    return StoryId(uuid5(STORY_NAMESPACE, f"{item_id}/{revision if held else 1}"))


def text_arrival(held: Member, arrived: ItemEvidence, *, told_apart: bool) -> TextArrival:
    """What newer evidence is to the story that holds its item as ``held``. ``told_apart``: from that story, by the
    versions their titles name (``story_desk.domain.versions.told_apart``).

    ``held``: nothing newer. ``first-text``: the story has the item by its titles alone, and now it can be read; the
    same story improves, and no judge is asked whether it is news. ``another-text``: the address says something else
    than what the story was made from; only this asks whether it is news, and news is a story of its own that follows
    the held one. So when in doubt it is ``another-text``: also a first text when a source calls the
    item something new since the story was made, whatever the two titles are, and one that is told apart."""
    if arrived.revision <= held.revision:
        return "held"
    renamed = any(each.since > held.revision for each in arrived.source_titles)
    return "first-text" if arrived.readable and not held.readable and not renamed and not told_apart else "another-text"
