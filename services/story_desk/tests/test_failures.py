"""When the judge cannot answer: what counts as an attempt, how an item revision waits, and what is given up past the
bound (``domain.attempts``, ``app.failures``), through the real desk on Postgres."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast, get_args
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId, StoryId
from models.port import JudgeDatum, JudgeTask, ModelError, Vector
from persistence.sqlalchemy.database import Database
from primitives.result import Err, Result
from sameness.place import NewAnswer, PlaceAnswer, SameAnswer
from sameness.tasks import JudgeError, ModelFailed, NotOffered
from story_desk.adapters.tables import SHARED, PlacementRow
from story_desk.domain.attempts import Stage, is_attempt, reason_of
from story_desk.domain.headline import StoryWords
from story_desk.domain.placement import ItemRevisionRef

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Desk, Kit, Models, Units

pytestmark = pytest.mark.anyio

STAGES: tuple[Stage, ...] = get_args(Stage.__value__)
MODEL_ERRORS: tuple[ModelError, ...] = get_args(ModelError.__value__)
EVERY_ERROR: tuple[JudgeError, ...] = (*(ModelFailed(each) for each in MODEL_ERRORS), NotOffered(StoryId(UUID(int=9))))


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("error", EVERY_ERROR)
def test_a_reason_is_only_ever_of_the_closed_vocabulary(error: JudgeError, stage: Stage) -> None:
    vocabulary = {f"{each}-model-{kind}" for each in STAGES for kind in MODEL_ERRORS}
    vocabulary |= {f"{each}-not-offered" for each in STAGES}
    reason = reason_of(error, stage)
    assert reason in vocabulary
    assert reason.startswith(f"{stage}-")
    assert "00000000" not in reason, "the id the model named is outside text"


@pytest.mark.parametrize("others_answered", [False, True])
def test_what_counts_as_an_attempt(others_answered: bool) -> None:
    assert not is_attempt(ModelFailed("unavailable"), others_answered=others_answered)
    assert is_attempt(ModelFailed("unanswered"), others_answered=others_answered) is others_answered
    for error in (ModelFailed("malformed"), ModelFailed("refused"), NotOffered(StoryId(UUID(int=9)))):
        assert is_attempt(error, others_answered=others_answered)


async def waiting(database: Database, revision: ItemRevisionRef) -> tuple[int, bool, str] | None:
    """The revision's waiting work: its attempts, whether it is lost, and why it waits."""
    held = SHARED.waiting_work.c
    async with database.sessions() as session:
        row = (
            await session.execute(select(held.attempts, held.lost, held.reason).where(held.subject == revision.subject))
        ).one_or_none()
    return None if row is None else (row.attempts, row.lost, row.reason)


async def placements(database: Database) -> int:
    async with database.sessions() as session:
        return len((await session.scalars(select(PlacementRow))).all())


def first(item_id: ItemId) -> ItemRevisionRef:
    return ItemRevisionRef(item_id, 1)


async def test_an_outage_longer_than_any_bound_loses_nothing_and_places_the_item_once_it_ends(
    database: Database, desk: "Desk", kit: "Kit"
) -> None:
    desk.models.fails = "unavailable"
    item = kit.seen("a")
    await desk.told(item, kit.evidence("a"))
    for read in range(1, 6):  # the bound is 2 attempts
        assert await desk.take(kit.seen("a", read=read)) == []
    assert await waiting(database, first(item.item_id)) == (0, False, "judge-model-unavailable")

    desk.models.fails = None
    (founded,) = await desk.take(kit.seen("a", read=6))
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert founded.story_id == story.story_id
    assert await waiting(database, first(item.item_id)) is None


async def test_unanswered_counts_only_once_the_models_have_placed_another_item_since(
    database: Database, desk: "Desk", kit: "Kit"
) -> None:
    waits, other = kit.seen("a"), kit.seen("b")
    await desk.take(other)  # held, half an item: nothing waits yet for it to resume
    desk.models.fails = "unanswered"
    await desk.told(waits, kit.evidence("a"))
    await desk.take(kit.seen("a", read=1))
    assert await waiting(database, first(waits.item_id)) == (0, False, "judge-model-unanswered"), "maybe it is down"

    desk.models.fails = None
    assert len(await desk.take(kit.evidence("b"))) == 1, "its own item is placed first"
    desk.models.fails = "unanswered"
    await desk.take(kit.seen("a", read=2))
    assert await waiting(database, first(waits.item_id)) == (1, False, "judge-model-unanswered"), "it is the item"
    await desk.take(kit.seen("a", read=3))
    assert await waiting(database, first(waits.item_id)) == (1, False, "judge-model-unanswered"), "none placed since"


def _names_a_story_not_offered(asked: dict[str, JudgeDatum]) -> SameAnswer | NewAnswer:
    return SameAnswer.model_validate({"verdict": "same", "story_id": str(UUID(int=9)), "subjects": ()})


@pytest.mark.parametrize("failure", ["malformed", "refused", "not-offered"])
async def test_past_the_bound_a_judge_failure_loses_the_revision_and_a_newer_one_starts_afresh(
    database: Database, units: "Units", kit: "Kit", failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    models = kit.Models(verdict=_names_a_story_not_offered) if failure == "not-offered" else kit.Models()
    models.fails = None if failure == "not-offered" else cast("ModelError", failure)
    desk = kit.Desk(units, models)
    item = kit.seen("a", title="Secret words")
    reason = "judge-not-offered" if failure == "not-offered" else f"judge-model-{failure}"

    with caplog.at_level(logging.WARNING, logger="story_desk.app.failures"):
        await desk.told(item, kit.evidence("a", "Secret words | Site", text="Secret text"))
        assert await waiting(database, first(item.item_id)) == (1, False, reason), "counted at once"
        await desk.take(kit.seen("a", read=1, title="Secret words"))
    assert await waiting(database, first(item.item_id)) == (2, True, reason)
    assert await desk.story_of(item.item_id) is None, "no story is founded without the judge"
    assert await placements(database) == 0
    assert await desk.look(lambda scope: scope.held.ready(item.item_id)) is None
    (lost,) = [record for record in caplog.records if record.name == "story_desk.app.failures"]
    message = lost.getMessage()
    assert item.item_id in message
    assert "revision 1" in message
    assert reason in message
    assert "Secret" not in caplog.text

    models.verdict, models.fails = kit.Models().verdict, None
    (founded,) = await desk.take(kit.evidence("a", "Secret words again | Site", revision=2))
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert founded.story_id == story.story_id
    assert [member.revision for member in story.members] == [2]


@dataclass
class _NoWords:
    """The models, but the headline judge answers nothing it can use."""

    models: "Models"

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        return await self.models.embed(texts)

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        if task.answer is PlaceAnswer:
            return await self.models.judge(task)
        return Err("malformed")


async def test_past_the_bound_a_words_failure_places_the_item_on_the_verdict_with_the_titles_words(
    database: Database, units: "Units", kit: "Kit"
) -> None:
    desk = kit.Desk(units, cast("Models", _NoWords(kit.Models())))
    item = kit.seen("a")
    assert await desk.told(item, kit.evidence("a", "Harbor DB 3.1 released | Site")) == []
    assert await waiting(database, first(item.item_id)) == (1, False, "words-model-malformed")
    (founded,) = await desk.take(kit.seen("a", read=1))
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert founded.story_id == story.story_id
    assert story.telling.words == StoryWords(headline=founded.headline, summary=None)
    assert founded.headline == "Harbor DB 3.1 released"
    assert await placements(database) == 1
    assert await waiting(database, first(item.item_id)) is None


async def test_waiting_work_whose_revision_is_placed_already_is_done(
    database: Database, desk: "Desk", kit: "Kit"
) -> None:
    desk.models.fails = "unavailable"
    item = kit.seen("a")
    await desk.told(item, kit.evidence("a"))
    desk.models.fails = None
    assert len(await desk.take(kit.evidence("a", revision=2))) == 1
    assert await waiting(database, first(item.item_id)) is not None, "the newer revision was placed, not this one"

    assert await desk.take(kit.seen("b")) == [], "half an item: the oldest waiting work is resumed"
    assert await waiting(database, first(item.item_id)) is None


async def test_waiting_work_that_can_no_longer_be_placed_ends_lost_at_the_bound(
    database: Database, desk: "Desk", kit: "Kit"
) -> None:
    desk.models.fails = "unavailable"
    item = kit.seen("a")
    await desk.told(item, kit.evidence("a"))
    desk.models.fails = "malformed"
    await desk.told(kit.evidence("a", revision=2), kit.seen("a", read=1))
    assert await waiting(database, ItemRevisionRef(item.item_id, 2)) == (2, True, "judge-model-malformed")

    desk.models.fails = None
    await desk.take(kit.seen("b"))
    assert await waiting(database, first(item.item_id)) == (1, False, "judge-model-unavailable")
    await desk.take(kit.seen("b", read=1))
    assert await waiting(database, first(item.item_id)) == (2, True, "judge-model-unavailable")
    assert await desk.story_of(item.item_id) is None
