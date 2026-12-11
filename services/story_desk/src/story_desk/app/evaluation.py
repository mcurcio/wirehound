"""How often the judgement is wrong, measured on labelled pairs with the code and the models the service uses.

Every pair's first item has founded a story; then each second item is placed among all of them. So the number of stories
offered and the distance are measured too, not only what the judge makes of the right one."""

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Final, Literal, final

from pydantic import BaseModel, ConfigDict

from checked_line.link import CheckedLink
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, ReadId, SourceId
from contracts.internal.events import ItemEvidence, ItemSeen, Member, SourceTitle
from contracts.published import Lead
from models.port import Vector
from primitives.errors import Unavailable
from primitives.result import Err, Ok
from story_desk.app.judges import Judges
from story_desk.domain.headline import words_of
from story_desk.domain.placement import Development, ModelFailed, Near, PlacementError, Same, reason_of
from story_desk.domain.story import found
from story_desk.domain.versions import titles_of
from story_desk.ports import Offered, ReadyItem

type Label = Literal["same", "development", "new"]


class PairItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    title: UntrustedText
    text: UntrustedText
    """Empty for an item whose page could not be read."""
    link: CheckedLink


class Pair(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    first: PairItem
    second: PairItem
    label: Label
    """What the second item is to the story of the first."""


@final
@dataclass(frozen=True, slots=True)
class Measured:
    pair: Pair
    answer: str
    """``same``, ``development`` or ``new``; ``same as <id>`` or ``development of <id>`` when it named another pair's
    story; or why there was no answer."""
    distance: float
    """Between the pair's two items."""
    rank: int
    """1 when no story is nearer to the second item than the first one's; ``nearest_k`` has to be at least this."""

    @property
    def wrong_join(self) -> bool:
        """News lost: it went into a story that does not tell it."""
        return self.answer.startswith("same") and not (self.answer == self.pair.label == "same")

    @property
    def wrong_split(self) -> bool:
        """News repeated."""
        return self.pair.label == "same" and not self.answer.startswith("same")


_AT_ONCE: Final = 4
"""Pairs asked about side by side."""


async def measure(
    pairs: Sequence[Pair], judges: Judges, *, nearest_k: int, max_distance: float, now: datetime
) -> tuple[Measured, ...]:
    """Raises ``Unavailable`` when the endpoint does not answer: half a measurement would look like a result."""
    slots = asyncio.Semaphore(_AT_ONCE)

    async def told(pair: Pair) -> tuple[Offered, Vector]:
        async with slots:
            return await _told(_item(pair.first, now - timedelta(days=1)), judges, now)

    async def meant(pair: Pair) -> Vector:
        async with slots:
            return await _meaning(_item(pair.second, now), judges)

    stories = await asyncio.gather(*(told(pair) for pair in pairs))
    vectors = await asyncio.gather(*(meant(pair) for pair in pairs))

    async def placed(place: int) -> Measured:
        pair, distances = pairs[place], [_distance(vectors[place], meant) for _, meant in stories]
        nearest = sorted(range(len(stories)), key=lambda each: distances[each])
        offered = [stories[each][0] for each in nearest[:nearest_k] if distances[each] <= max_distance]
        async with slots:
            verdict = await judges.verdict(_item(pair.second, now), offered, None)
        own = stories[place][0].story.story_id
        others = {story.story.story_id: other.id for (story, _), other in zip(stories, pairs, strict=True)}
        match verdict:
            case Ok(value=Same(story_id=story_id)):
                answer = "same" if story_id == own else f"same as {others[story_id]}"
            case Ok(value=Development(follows=story_id)):
                answer = "development" if story_id == own else f"development of {others[story_id]}"
            case Ok():
                answer = "new"
            case Err(error=error):
                answer = _why(error)
        return Measured(pair, answer, distances[place], nearest.index(place) + 1)

    return tuple(await asyncio.gather(*(placed(place) for place in range(len(pairs)))))


def report(measured: Sequence[Measured], *, judge_model: str, embed_model: str, settings: str) -> str:
    """Every wrong pair by its id, the two totals, then each pair's distance."""
    joins = [each for each in measured if each.wrong_join]
    splits = [each for each in measured if each.wrong_split]
    lines = [
        f"judge {judge_model}, embeddings {embed_model}, {settings}, {len(measured)} pairs",
        *(f"wrong join   {each.pair.id}: {each.pair.label}, judged {each.answer}" for each in joins),
        *(f"wrong split  {each.pair.id}: same, judged {each.answer}" for each in splits),
        f"{len(joins)} wrong joins (news lost), {len(splits)} wrong splits (news repeated)",
        "",
        "distance  rank  label        judged       pair",
        *(
            f"{each.distance:8.3f}  {each.rank:4}  {each.pair.label:11}  {each.answer:11}  {each.pair.id}"
            for each in sorted(measured, key=lambda each: each.distance)
        ),
    ]
    return "\n".join(lines)


async def _meaning(item: ReadyItem, judges: Judges) -> Vector:
    match await judges.meaning(item):
        case Ok(value=vector) if vector is not None:
            return vector
        case Err(error=error):
            raise Unavailable(f"the embedding model ({_why(error)})")
    raise ValueError("an item of a pair says nothing")


async def _told(item: ReadyItem, judges: Judges, now: datetime) -> tuple[Offered, Vector]:
    vector = await _meaning(item, judges)
    match await judges.words(item, follows=None):
        case Ok(value=words):
            pass
        case Err(error=error):
            _why(error)
            words = words_of(None, item.title, readable=False)  # as the service tells it after its last attempt
    seen = item.sighting
    member = Member(
        item_id=item.item_id,
        revision=1,
        readable=item.evidence.readable,
        source_id=seen.source_id,
        publisher=seen.publisher,
        link=seen.link,
    )
    lead = Lead(url=seen.link, publisher=seen.publisher, readable=member.readable)
    versions = titles_of(item.evidence)
    story = found(member, lead, words.headline, words.summary, versions, seen.sighted_at, None, held=False, now=now)
    return Offered(Near(story.story_id, story.versions), story), vector


def _why(error: PlacementError) -> str:
    if error in (ModelFailed("unavailable"), ModelFailed("unanswered")):
        raise Unavailable("the model endpoint")
    return reason_of(error)


def _item(item: PairItem, seen: datetime) -> ReadyItem:
    item_id, source = ItemId(sha256(item.link.encode()).hexdigest()), SourceId("pairs")
    sighting = ItemSeen(
        item_id=item_id,
        read_id=ReadId(f"{source}@{seen:%Y-%m-%dT%H:%MZ}"),
        link=item.link,
        source_id=source,
        publisher=Host("example.com"),
        title=item.title,
        sighted_at=seen,
    )
    evidence = ItemEvidence(
        item_id=item_id,
        revision=1,
        source_titles=(SourceTitle(source_id=source, title=item.title, since=1),),
        title=item.title,
        title_since=1,
        text=item.text,
        readable=bool(item.text.untrusted_str().strip()),
    )
    ready = ReadyItem.of([sighting], [evidence])
    assert ready is not None  # noqa: S101 - narrows the type: both halves are given
    return ready


def _distance(one: Vector, other: Vector) -> float:
    """Cosine distance, as the service's index measures it."""
    length = math.hypot(*one) * math.hypot(*other)
    return 1 - math.sumprod(one, other) / length if length else 1.0
