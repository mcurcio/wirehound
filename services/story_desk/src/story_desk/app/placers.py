"""Placers (``story_desk.ports.Placer``)."""

from checked_line.line import check_line
from contracts.ids import StoryId
from primitives.result import Err, Ok
from story_desk.domain.headline import cleaned_title
from story_desk.domain.placement import LineRefused, NewStory, first_step
from story_desk.ports import Placement, ReadyItem


class LinkPlacer:
    """S1: a held link is a sighting; else a new story headed by ``cleaned_title`` through ``check_line`` (a
    refusal is ``LineRefused``, parked). Deleted by S2."""

    async def place(self, item: ReadyItem, held_story: StoryId | None, attempt: int) -> Placement:
        step = first_step(held_story, (), max_distance=0, offer=0)
        if not isinstance(step, NewStory):
            return Placement(outcome=step, headline=None, mark=None)
        match check_line(cleaned_title(item.title)):
            case Ok(value=headline):
                return Placement(outcome=step, headline=headline, mark=None)
            case Err(error=refusal):
                return Placement(outcome=LineRefused(refusal), headline=None, mark=None)
