"""The questions Story desk puts to the models: what an item means, whether it is a story's own news, and which words
tell it. No database here: ``JudgedPlacer`` asks them for the service, ``evaluation`` to measure the answers."""

from collections.abc import Sequence
from typing import Final, final

from checked_line.pruning import readable
from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.port import JudgeDatum, JudgeTask, ModelPort, PromptRef, Vector
from primitives.result import Err, Ok, Result
from story_desk.domain.headline import HeadlineAnswer, StoryWords, words_of
from story_desk.domain.placement import (
    Development,
    ModelFailed,
    New,
    NewStory,
    PlacementError,
    Same,
    SameStoryAnswer,
    accept,
    first_step,
)
from story_desk.domain.story import Story
from story_desk.domain.titles import titles_since
from story_desk.ports import Offered, ReadyItem

_EMBEDDED_CHARACTERS: Final = 4_000
_JUDGED_CHARACTERS: Final = 12_000
"""How much of a text is sent. News says what is new at its start, and an endpoint refuses a text over its limit, which
for embeddings is often 8192 tokens: a token can be as short as one character."""


@final
class Judges:
    def __init__(self, *, models: ModelPort, same_story_prompt: PromptRef, headline_prompt: PromptRef) -> None:
        self._models = models
        self._same_story = same_story_prompt
        self._headline = headline_prompt

    async def meaning(self, item: ReadyItem) -> Result[Vector | None, ModelFailed]:
        """The vector of what the item says: its title, and its text or else its source's excerpt. ``None`` when
        it says nothing, which no endpoint has to take."""
        text = item.evidence.text if item.evidence.readable else item.excerpt
        said = readable(UntrustedText(f"{item.title.untrusted_str()}\n{'' if text is None else text.untrusted_str()}"))
        if not said:
            return Ok(None)
        match await self._models.embed([UntrustedText(said[:_EMBEDDED_CHARACTERS])]):
            case Ok(value=(vector,)):
                return Ok(vector)
            case Err(error=error):
                return Err(ModelFailed(error))
            case Ok():
                return Err(ModelFailed("malformed"))

    async def verdict(
        self, item: ReadyItem, offered: Sequence[Offered], held_story: StoryId | None
    ) -> Result[Same | Development | New, PlacementError]:
        """Which of the stories ``item`` belongs to or moves on from. With none offered nobody is asked."""
        near = [each.near for each in offered]
        step = first_step(near)
        if isinstance(step, NewStory):
            return Ok(New())
        data: dict[str, JudgeDatum] = {**_said(item), "offered": step.offered}
        if held_story in step.offered:
            data["last_story_of_this_address"] = (held_story,)
        for each in offered:
            story = each.story
            data[f"story {story.story_id} headline"] = story.headline
            data[f"story {story.story_id} summary"] = story.summary
            data[f"story {story.story_id} first_seen"] = story.first_seen
        about = {"item": item.item_id, "offered": " ".join(map(str, step.offered)), "held_story": str(held_story or "")}
        task = JudgeTask(prompt=self._same_story, data=data, answer=SameStoryAnswer, about=about)
        match await self._models.judge(task):
            case Ok(value=answer):
                return accept(answer, near, item.evidence)
            case Err(error=error):
                return Err(ModelFailed(error))

    async def words(self, item: ReadyItem, *, follows: Story | None) -> Result[StoryWords, ModelFailed]:
        """The headline and summary that tell ``item``. ``follows``: the story it is a development of, so the headline
        has to say what is new since."""
        data = _said(item)
        if data.keys() == {"seen"}:  # it says nothing, so there is nothing to ask about
            return Ok(words_of(None, item.title, readable=False))
        about: dict[str, str] = {"item": item.item_id}
        if follows is not None:
            data["earlier_headline"] = follows.headline
            about["follows"] = str(follows.story_id)
        task = JudgeTask(prompt=self._headline, data=data, answer=HeadlineAnswer, about=about)
        match await self._models.judge(task):
            case Ok(value=answer):
                return Ok(words_of(answer, item.title, readable=item.evidence.readable))
            case Err(error=error):
                return Err(ModelFailed(error))


def _said(item: ReadyItem) -> dict[str, JudgeDatum]:
    """What an item says, for either judge: every title, the one it goes by and then the newest first (an address
    renamed over an unchanged page brings a text that does not mention what is new), then its text, or the source's
    excerpt when there is none. Cut after what is hidden is out, which could fill the part that is sent."""
    every = (item.title, *(title for _, title in titles_since(item.evidence)))
    titles = dict.fromkeys(title for title in every if readable(title))
    data: dict[str, JudgeDatum] = {f"title_{place}": title for place, title in enumerate(titles, start=1)}
    name, told = ("text", item.evidence.text) if item.evidence.readable else ("excerpt", item.excerpt)
    if told is not None and (shown := readable(told)):
        data[name] = UntrustedText(shown[:_JUDGED_CHARACTERS])
    return {**data, "seen": item.last_sighted_at}
