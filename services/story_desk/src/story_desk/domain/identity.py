"""The id of the story an item founds. No clock, no counter of our own: it rests on what is in the events and on
whether a story holds the item already. Which story an item belongs to is the judge's alone."""

from typing import Final
from uuid import UUID, uuid5

from contracts.ids import ItemId, StoryId

STORY_NAMESPACE: Final = UUID("a9cd0472-a9e4-4038-8c21-4f136be1a71f")
"""Never changes: every story's id is made in it."""


def story_id_of(item_id: ItemId, revision: int, *, held: bool) -> StoryId:
    """The id of the story an item founds with what its address says at ``revision``; ``held``: a story holds the item
    already.

    An item's first story has one id, whatever founded it. Events of one item are handled side by side, and an item can
    wait until a newer text has replaced the one it came with, so which revision founds that story is a matter of
    timing: in the id, the same events would make another story the next time. Only a later story, of an address that
    changed for good, is named by its revision as well."""
    return StoryId(uuid5(STORY_NAMESPACE, f"{item_id}/{revision if held else 1}"))
