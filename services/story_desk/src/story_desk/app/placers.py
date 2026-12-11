"""``JudgedPlacer`` (``story_desk.ports.Placer``)."""

from typing import Final, final

from contracts.ids import StoryId
from models.port import ModelPort, PromptRef, Vector
from persistence.ports import Actor, CommandCause, UnitOfWork
from primitives.result import Err, Ok
from story_desk.app.judges import Judges
from story_desk.domain.headline import StoryWords
from story_desk.domain.identity import text_arrival
from story_desk.domain.placement import Development, Near, New, PlacementError, Same
from story_desk.domain.story import Story
from story_desk.ports import Offered, Placement, ReadyItem, StoryDeskScope

_READING: Final = Actor("story-desk", CommandCause("place"))
"""Of transactions that only read: it is written nowhere."""


@final
class JudgedPlacer:
    """Places an item by what it says: the stories nearest in meaning go to the same-story judge, and the headline judge
    writes the words of a new one. An item's first text improves the story its title made, and is judged by nobody."""

    def __init__(
        self,
        *,
        models: ModelPort,
        units: UnitOfWork[StoryDeskScope],
        nearest_k: int,
        max_distance: float,
        same_story_prompt: PromptRef,
        headline_prompt: PromptRef,
    ) -> None:
        self._judges = Judges(models=models, same_story_prompt=same_story_prompt, headline_prompt=headline_prompt)
        self._units = units
        self._nearest_k = nearest_k
        self._max_distance = max_distance

    async def place(self, item: ReadyItem, held_story: StoryId | None) -> Placement:
        holder = await self._units.run(_READING, lambda scope: _holder(scope, item, held_story))
        if holder is not None and _is_first_text(item, holder):
            return await self._improve(item, holder.story)
        if holder is not None:
            item = item.apart_from(holder.near)
        match await self._judges.meaning(item):
            case Err(error=failed):
                return _placement(item, failed)
            case Ok(value=vector):
                pass
        offered = await self._units.run(_READING, lambda scope: self.offered(scope, item, vector, held_story))
        ids = tuple(each.near.story_id for each in offered)
        if vector is None and holder is not None:  # it says nothing any more: no news
            return _placement(item, Same(story_id=holder.story.story_id), offered=ids)
        match await self._judges.verdict(item, offered, held_story):
            case Err(error=refused):
                return _placement(item, refused, vector=vector, offered=ids)
            case Ok(value=outcome):
                pass
        by_id = {each.story.story_id: each for each in offered}
        if isinstance(outcome, Same) and not _first_read(item, by_id[outcome.story_id].story):
            return _placement(item, outcome, vector=vector, offered=ids)
        follows = by_id[outcome.follows] if isinstance(outcome, Development) else None
        if follows is not None:
            item = item.apart_from(follows.near)
        match await self._judges.words(item, follows=None if follows is None else follows.story):
            case Err(error=failed):
                return _placement(item, failed, vector=vector, offered=ids)
            case Ok(value=words):
                return _placement(item, outcome, vector=vector, offered=ids, words=words)

    async def _improve(self, item: ReadyItem, story: Story) -> Placement:
        same = Same(story_id=story.story_id)
        if not _first_read(item, story):  # the story is told by another item's words
            return _placement(item, same)
        match await self._judges.meaning(item):
            case Err(error=failed):
                return _placement(item, failed)
            case Ok(value=vector):
                pass
        match await self._judges.words(item, follows=None):
            case Err(error=failed):
                return _placement(item, failed, vector=vector)
            case Ok(value=words):
                return _placement(item, same, vector=vector, words=words)

    async def offered(
        self, scope: StoryDeskScope, item: ReadyItem, vector: Vector | None, held_story: StoryId | None
    ) -> tuple[Offered, ...]:
        holder = await _holder(scope, item, held_story)
        if holder is not None and _is_first_text(item, holder):
            return ()
        found: list[Offered] = []
        if vector is not None:
            for near in await scope.index.nearest(vector, k=self._nearest_k, max_distance=self._max_distance):
                if near == held_story:
                    continue
                story = await scope.stories.get(near)
                if story is not None:
                    found.append(Offered(Near(near, story.versions), story))
        return (*found, holder) if holder is not None else tuple(found)


def _placement(
    item: ReadyItem,
    outcome: Same | Development | New | PlacementError,
    *,
    vector: Vector | None = None,
    offered: tuple[StoryId, ...] = (),
    words: StoryWords | None = None,
) -> Placement:
    return Placement(item.item_id, item.title, outcome, vector=vector, offered=offered, words=words)


async def _holder(scope: StoryDeskScope, item: ReadyItem, held_story: StoryId | None) -> Offered | None:
    """The story that holds the item's last text; ``None`` also when it holds a value no reader may see any more."""
    story = None if held_story is None else await scope.stories.get(held_story)
    if story is None:
        return None
    return Offered(Near(story.story_id, story.versions, held_at=_revision_in(story, item)), story)


def _revision_in(story: Story, item: ReadyItem) -> int:
    return next(member.revision for member in story.members if member.item_id == item.item_id)


def _is_first_text(item: ReadyItem, holder: Offered) -> bool:
    member = next(member for member in holder.story.members if member.item_id == item.item_id)
    arrival = text_arrival(member, item.evidence, told_apart=holder.near.told_apart(item.evidence))
    return arrival == "first-text"


def _first_read(item: ReadyItem, story: Story) -> bool:
    """Whether ``item`` leads ``story`` and can be read for the first time, so that it gives the story its words."""
    return (
        item.evidence.readable
        and item.item_id == story.lead_item_id
        and not any(member.item_id == item.item_id and member.readable for member in story.members)
    )
