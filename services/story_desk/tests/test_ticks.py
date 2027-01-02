"""Item events store, ticks place: what a tick chooses, what it is paid for, and that a paid verdict is used."""

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, update

from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId
from contracts.internal.events import StoryChanged
from models.port import TRACE_GROUP, ModelError
from persistence.sqlalchemy.database import Database
from primitives.result import Err, Result
from sameness.place import PlaceAnswer
from story_desk.adapters.tables import SHARED, HeldEvidenceRow, HeldSightingRow, KeptVerdictRow, PlacementRow

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Desk, Kit, Units

    from models.port import JudgeTask

pytestmark = pytest.mark.anyio


async def _hold(desk: "Desk", kit: "Kit", name: str, *, read: int = 0, title: str | None = None) -> ItemId:
    seen = kit.seen(name, read=read)
    assert await desk.deliver(seen) == []
    assert await desk.deliver(kit.evidence(name, title or f"{name} happened | Site")) == []
    return seen.item_id


def _leads(told: list[StoryChanged]) -> list[ItemId]:
    return [story.lead_item_id for story in told]


async def _why(database: Database) -> list[str]:
    async with database.sessions() as session:
        return list(await session.scalars(select(SHARED.waiting_work.c.reason)))


async def _verdicts(database: Database) -> int:
    async with database.sessions() as session:
        return len((await session.scalars(select(KeptVerdictRow))).all())


async def test_item_events_ask_no_model_and_each_tick_places_one_item_the_newest_first(
    desk: "Desk", kit: "Kit"
) -> None:
    middle = await _hold(desk, kit, "harbor", read=1)
    old = await _hold(desk, kit, "basalt", read=-24 * 365)
    new = await _hold(desk, kit, "quay", read=2)
    assert (desk.models.embedded, desk.models.placed) == ([], [])
    placed = []
    for asked in range(1, 4):
        placed += _leads(await desk.tick())
        assert len(desk.models.placed) == asked
    assert placed == [new, middle, old], "an old item is placed too, once nothing newer is left"
    assert await desk.tick() == []
    assert len(desk.models.placed) == 3


async def test_an_old_item_joins_the_story_it_belongs_to(desk: "Desk", kit: "Kit") -> None:
    await _hold(desk, kit, "one", title="Basalt shuts its bridge")
    (founded,) = await desk.tick()
    await _hold(desk, kit, "two", read=-24 * 365, title="Basalt shuts its bridge for good")
    (joined,) = await desk.tick()
    assert joined.story_id == founded.story_id


async def test_items_never_tried_come_before_those_that_failed_and_those_in_the_order_they_were_tried(
    desk: "Desk", kit: "Kit"
) -> None:
    desk.models.fails = "unanswered"
    first = await _hold(desk, kit, "harbor", read=5)
    await desk.tick()
    second = await _hold(desk, kit, "basalt", read=6)
    await desk.tick()
    desk.models.fails = None
    never_tried = await _hold(desk, kit, "quay")
    placed = [lead for _ in range(3) for lead in _leads(await desk.tick())]
    assert placed == [never_tried, first, second]


async def test_after_the_models_answered_nobody_the_newest_comes_first(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    """A spent limit lasts for hours: what came last must not wait behind all that was tried in vain."""
    desk.models.fails = "unanswered"
    waited = await _hold(desk, kit, "harbor", read=9)
    await desk.tick()
    desk.models.fails = "unavailable"
    tried = []
    for read, name in enumerate(("basalt", "quay", "ferry")):
        tried.append(await _hold(desk, kit, name, read=read))
        assert await desk.tick() == []
    assert sorted(await _why(database)) == ["judge-model-unanswered"] + ["judge-model-unavailable"] * 3
    desk.models.fails = None
    placed = [lead for _ in range(4) for lead in _leads(await desk.tick())]
    assert placed == [waited, *reversed(tried)], "the longest waiting shows that they answer, then the newest first"


async def test_one_item_the_models_are_unavailable_for_holds_up_no_other(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    older = await _hold(desk, kit, "harbor")
    newest = await _hold(desk, kit, "basalt", read=1)
    judge = desk.models.judge

    async def not_basalt(task: "JudgeTask[Any]") -> Result[Any, ModelError]:
        if task.answer is PlaceAnswer and kit.first_word(task.data["report"]) == "basalt":
            return Err("unavailable")
        return await judge(task)

    with monkeypatch.context() as patched:
        patched.setattr(desk.models, "judge", not_basalt)
        assert await desk.tick() == []
        assert _leads(await desk.tick()) == [older]
    assert _leads(await desk.tick()) == [newest]


async def test_a_tick_held_up_too_long_places_nothing(desk: "Desk", kit: "Kit") -> None:
    item = await _hold(desk, kit, "harbor")
    assert await desk.tick(late=timedelta(minutes=5, seconds=1)) == []
    assert desk.models.embedded == []
    assert _leads(await desk.tick(late=timedelta(minutes=5))) == [item]


async def test_an_item_whose_link_no_longer_passes_holds_up_no_other(
    desk: "Desk", kit: "Kit", database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("story_desk.adapters.repositories._PAGE", 1)
    older = await _hold(desk, kit, "harbor")
    broken = await _hold(desk, kit, "basalt", read=1)
    async with database.engine.begin() as connection:
        row = HeldSightingRow
        await connection.execute(update(row).where(row.item_id == broken).values(link="http://localhost/"))
    assert _leads(await desk.tick()) == [older]
    assert await desk.tick() == []


def _without_words(desk: "Desk", monkeypatch: pytest.MonkeyPatch) -> None:
    judge = desk.models.judge

    async def no_words(task: "JudgeTask[Any]") -> Result[Any, ModelError]:
        return await judge(task) if task.answer is PlaceAnswer else Err("unavailable")

    monkeypatch.setattr(desk.models, "judge", no_words)


async def test_a_verdict_whose_words_failed_is_not_asked_for_again(
    desk: "Desk", kit: "Kit", database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        _without_words(desk, patched)
        item = await _hold(desk, kit, "harbor")
        assert await desk.tick() == []
        assert await _why(database) == ["words-model-unavailable"]
    assert await _verdicts(database) == 1

    await desk.deliver(kit.seen("harbor", read=1))  # its list page was read again: the item says nothing new
    assert _leads(await desk.tick()) == [item]
    (asked,) = desk.models.placed
    async with database.sessions() as session:
        placement_id = await session.scalar(select(PlacementRow.placement_id))
    assert asked.about[TRACE_GROUP] == str(placement_id), "the placement is named as the verdict's own trace names it"
    assert desk.models.told_about[-1][TRACE_GROUP] == str(placement_id)
    assert await _verdicts(database) == 0, "carried out"


async def test_a_kept_verdict_is_asked_for_again_once_the_question_is_another(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        _without_words(desk, patched)
        await _hold(desk, kit, "one", title="Basalt shuts its bridge")
        await desk.tick()  # judged new: nothing is near
    await _hold(desk, kit, "two", read=1, title="Basalt shuts its bridge for good")
    (founded,) = await desk.tick()
    (joined,) = await desk.tick()
    assert joined.story_id == founded.story_id, "the story placed meanwhile is offered, so the old verdict is not used"
    assert len(desk.models.placed) == 3


async def test_an_item_that_moves_while_it_is_judged_is_left_for_the_next_tick(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    item = await _hold(desk, kit, "harbor")
    judge = desk.models.judge

    async def meanwhile(task: "JudgeTask[Any]") -> Result[Any, ModelError]:
        await desk.deliver(kit.evidence("harbor", "harbor happened again", revision=2))
        return await judge(task)

    with monkeypatch.context() as patched:
        patched.setattr(desk.models, "judge", meanwhile)
        assert await desk.tick() == []
    assert len(desk.models.placed) == 1, "one delivery never pays for two judgements"
    (told,) = await desk.tick()
    assert [(member.item_id, member.revision) for member in told.members] == [(item, 2)]


@pytest.mark.parametrize("late", ["judge", "words"])
async def test_a_model_that_takes_longer_than_a_placing_may_is_unanswered(
    units: "Units", kit: "Kit", database: Database, monkeypatch: pytest.MonkeyPatch, late: str
) -> None:
    desk = kit.Desk(units, seconds=1.0)
    judge = desk.models.judge

    async def slow(task: "JudgeTask[Any]") -> Result[Any, ModelError]:
        if (task.answer is PlaceAnswer) == (late == "judge"):
            await asyncio.sleep(60)
        return await judge(task)

    monkeypatch.setattr(desk.models, "judge", slow)
    await _hold(desk, kit, "harbor")
    assert await desk.tick() == []
    assert await _why(database) == [f"{late}-model-unanswered"]
    assert await _verdicts(database) == (late == "words")


async def test_an_answer_with_characters_no_record_can_hold_is_kept_without_them(desk: "Desk", kit: "Kit") -> None:
    spoilt = kit.founds().model_copy(update={"happening": UntrustedText("It\x00 happened")})
    desk.models.verdict = lambda asked: spoilt
    item = await _hold(desk, kit, "harbor")
    assert _leads(await desk.tick()) == [item]
    story = await desk.story_of(item)
    assert story is not None
    assert story.description.happening == UntrustedText("It happened")


async def test_evidence_that_no_longer_passes_holds_up_no_other(desk: "Desk", kit: "Kit", database: Database) -> None:
    older = await _hold(desk, kit, "harbor")
    broken = await _hold(desk, kit, "basalt", read=1)
    async with database.engine.begin() as connection:
        row = HeldEvidenceRow
        await connection.execute(update(row).where(row.item_id == broken).values(refuses=["no such reason"]))
    assert _leads(await desk.tick()) == [older]


@pytest.mark.parametrize("breaks", ["decide", "commit"])
async def test_an_item_whose_handling_breaks_off_waits_behind_the_others_and_is_given_up(
    desk: "Desk", kit: "Kit", database: Database, monkeypatch: pytest.MonkeyPatch, breaks: str
) -> None:
    """Whatever ends the try, the models are paid for it at most once for every other item placed."""
    bad = await _hold(desk, kit, "basalt", read=9)
    handled = getattr(desk.placing, breaks)

    async def breaking(*given: Any) -> Any:
        item = given[0] if breaks == "decide" else given[1].item
        if item.item_id == bad:
            raise RuntimeError("no one foresaw this")
        return await handled(*given)

    monkeypatch.setattr(desk.placing, breaks, breaking)
    for each in range(2):  # the bound here is two attempts
        with pytest.raises(RuntimeError):
            await desk.tick()
        other = await _hold(desk, kit, f"quay{each}")
        assert _leads(await desk.tick()) == [other]
        assert await _why(database) == ["unfinished"]
    with pytest.raises(RuntimeError):
        await desk.tick()
    assert await desk.tick() == []  # its second counted attempt: given up
    assert await desk.tick() == []
    assert await _verdicts(database) == 0
    assert len(desk.models.told) <= 3 + 2


async def test_nothing_is_given_up_while_everything_breaks_off(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    items = {await _hold(desk, kit, name) for name in ("harbor", "basalt")}

    async def breaking(*given: Any) -> Any:
        raise RuntimeError("no one foresaw this")

    with monkeypatch.context() as patched:
        patched.setattr(desk.placing, "decide", breaking)
        for _ in range(8):
            with pytest.raises(RuntimeError):
                await desk.tick()
    assert set(_leads(await desk.tick()) + _leads(await desk.tick())) == items


async def test_a_try_overtaken_by_a_newer_revision_counts_as_no_failure(
    desk: "Desk", kit: "Kit", database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _hold(desk, kit, "harbor")
    decide = desk.placing.decide

    async def meanwhile(*given: Any) -> Any:
        decision = await decide(*given)
        await desk.deliver(kit.evidence("harbor", "harbor happened again", revision=2))
        return decision

    with monkeypatch.context() as patched:
        patched.setattr(desk.placing, "decide", meanwhile)
        assert await desk.tick() == []
    assert len(await desk.tick()) == 1
    assert await _why(database) == []


async def test_what_waits_of_an_older_revision_holds_up_no_other(desk: "Desk", kit: "Kit", database: Database) -> None:
    desk.models.fails = "unanswered"
    await _hold(desk, kit, "harbor")
    await desk.tick()
    await desk.deliver(kit.evidence("harbor", "harbor happened again", revision=2))
    await desk.tick()
    other = await _hold(desk, kit, "quay")
    await desk.tick()
    await desk.tick()  # harbor again, by its second revision: the first one's row goes
    desk.models.fails = None
    assert _leads(await desk.tick()) == [other]
    assert len(await desk.tick()) == 1
    assert await _why(database) == []


async def test_a_verdict_is_asked_for_again_once_the_source_says_something_else(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of a page that could not be read the judge reads the source's excerpt, which a later sighting can change."""
    with monkeypatch.context() as patched:
        _without_words(desk, patched)
        await desk.deliver(kit.seen("harbor", title="Harbor news"))
        await desk.deliver(kit.evidence("harbor", "Harbor news", readable=False))
        assert await desk.tick() == []
    again = kit.seen("harbor", read=1, title="Harbor news")
    await desk.deliver(again.model_copy(update={"excerpt": UntrustedText("The harbor burned down overnight")}))
    assert len(await desk.tick()) == 1
    assert len(desk.models.placed) == 2
