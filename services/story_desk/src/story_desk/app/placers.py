"""Placers (``story_desk.ports.Placer``)."""

from contracts.ids import StoryId
from story_desk.ports import Placement, ReadyItem


class LinkPlacer:
    """S1: a held link is a sighting; else a new story headed by ``cleaned_title`` through ``check_line`` (a
    refusal is ``LineRefused``, parked). Deleted by S2."""

    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement:
        raise NotImplementedError
