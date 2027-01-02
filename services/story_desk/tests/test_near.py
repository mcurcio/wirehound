"""Joining a very near story without the judge, and the report that says what each distance would have joined."""

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select

from contracts.internal.events import StoryChanged
from models.port import ModelError
from persistence.sqlalchemy.database import Database
from primitives.result import Err, Result
from story_desk.adapters.placed import placed
from story_desk.adapters.tables import PlacementRow
from story_desk.app.placing_report import Placed, report

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Desk, Kit, Units

pytestmark = pytest.mark.anyio


async def _place(desk: "Desk", kit: "Kit", name: str, title: str, *, readable: bool = True) -> StoryChanged:
    """The test's vectors: 0 apart when two titles start with the same word, 1 apart otherwise."""
    await desk.deliver(kit.seen(name, title=title))
    await desk.deliver(kit.evidence(name, title, readable=readable))
    (told,) = await desk.tick()
    return told


async def _joined_within(database: Database) -> list[float | None]:
    async with database.sessions() as session:
        return list(await session.scalars(select(PlacementRow.joined_within).order_by(PlacementRow.position)))


async def test_a_report_very_near_its_only_candidate_joins_it_and_the_judge_is_not_asked(
    units: "Units", kit: "Kit", database: Database
) -> None:
    desk = kit.Desk(units, join_distance=0.05)
    founded = await _place(desk, kit, "one", "Basalt shuts its bridge")
    joined = await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    assert joined.story_id == founded.story_id
    assert len(desk.models.placed) == 1, "founding asks; joining did not"
    assert await _joined_within(database) == [None, 0.05], "the record says who decided"


async def test_the_judge_is_asked_when_no_distance_is_set(desk: "Desk", kit: "Kit", database: Database) -> None:
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    assert len(desk.models.placed) == 2
    assert await _joined_within(database) == [None, None]


async def test_the_judge_chooses_between_two_near_stories(desk: "Desk", kit: "Kit") -> None:
    desk.models.verdict = lambda asked: kit.founds()
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    await _place(desk, kit, "two", "Basalt opens a school")
    desk.placing._join_distance = 0.05
    await _place(desk, kit, "three", "Basalt opens a school today")
    assert len(desk.models.placed) == 3


async def test_a_report_farther_than_the_distance_is_judged(
    units: "Units", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = kit.Desk(units, join_distance=0.05)
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    vector = desk.models._vector

    def apart(text: str) -> tuple[float, ...]:
        first, second, *rest = vector(text)
        return (first, 0.5, *rest) if "good" in text else (first, second, *rest)

    monkeypatch.setattr(desk.models, "_vector", apart)  # cosine distance 0.106
    await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    assert len(desk.models.placed) == 2


async def test_joining_without_the_judge_is_no_sign_that_the_judge_answers(
    units: "Units", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound is 2 attempts: counted after each near join, they would lose the item in the judge's outage."""
    desk = kit.Desk(units, join_distance=0.05)
    await _place(desk, kit, "one", "Basalt shuts its bridge")

    async def no_answer(task: object) -> Result[Any, ModelError]:
        return Err("unanswered")

    with monkeypatch.context() as patched:
        patched.setattr(desk.models, "judge", no_answer)
        await desk.deliver(kit.seen("far", title="Quay floods"))
        await desk.deliver(kit.evidence("far", "Quay floods"))
        assert await desk.tick() == []
        for near in ("two", "three", "four"):
            await _place(desk, kit, near, f"Basalt shuts its bridge {near}")
            assert await desk.tick() == []
    assert len(await desk.tick()) == 1, "it was not given up"


async def test_the_first_article_that_can_be_read_still_gives_the_story_its_words(units: "Units", kit: "Kit") -> None:
    desk = kit.Desk(units, join_distance=0.05)
    await _place(desk, kit, "one", "Basalt shuts its bridge", readable=False)
    joined = await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    assert (len(desk.models.placed), len(desk.models.told)) == (1, 2)
    assert joined.lead_item_id == kit.seen("two").item_id


async def test_the_log_is_read_back_with_the_distances_that_can_still_be_measured(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    desk.models.verdict = lambda asked: kit.founds()
    await _place(desk, kit, "three", "Basalt opens a school")
    await _place(desk, kit, "four", "Quay floods", readable=False)
    desk.placing._join_distance = 0.05
    await _place(desk, kit, "five", "Quay floods again")  # gives the story its words: the vector there is its own
    found = await placed(database, kit.finder.embed_model)
    assert [(each.outcome, each.offered, each.judged) for each in found] == [
        ("founded", 0, True),
        ("joined", 1, True),
        ("founded", 1, True),
        ("founded", 0, True),
        ("joined", 1, False),
    ]
    assert [each.distance for each in found] == [None, pytest.approx(0), pytest.approx(0), None, None]
    assert [each.distance for each in await placed(database, "another-model")] == [None] * 5


async def test_a_changed_page_judged_to_be_another_story_is_measured_from_the_story_it_leads(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    desk.models.verdict = lambda asked: kit.founds()
    await desk.deliver(kit.evidence("one", "Basalt opens a school", revision=2))
    await desk.tick()
    (_, again) = await placed(database, kit.finder.embed_model)
    assert (again.outcome, again.offered) == ("founded", 1)
    assert again.distance == pytest.approx(0)


async def test_a_reading_that_has_changed_since_is_not_measured(desk: "Desk", kit: "Kit", database: Database) -> None:
    await _place(desk, kit, "one", "Basalt shuts its bridge")
    await _place(desk, kit, "two", "Basalt shuts its bridge for good")
    await desk.deliver(kit.evidence("two", "Basalt says more", revision=2))
    (_, second) = await placed(database, kit.finder.embed_model)
    assert (second.offered, second.distance) == (1, None)


def test_the_report_counts_by_stories_offered_and_by_distance() -> None:
    first, last = date(2026, 1, 1), date(2026, 1, 3)
    told = report(
        [
            Placed(first, "founded", 0, None, judged=True),
            Placed(first, "joined", 1, 0.004, judged=True),
            Placed(first, "joined", 1, 0.03, judged=True),
            Placed(last, "founded", 1, 0.055, judged=True),
            Placed(last, "founded", 1, None, judged=True),
            Placed(last, "joined", 7, None, judged=True),
            Placed(last, "joined", 1, 0.001, judged=False),
        ]
    )
    assert told.splitlines() == [
        "6 placements the judge was asked for, 2026-01-01 to 2026-01-03, on 2 days; 1 joined without it",
        "",
        "stories offered  founded  joined",
        "none                   1       0",
        "one                    2       2",
        "more                   0       1",
        "",
        "one story offered: 3 of 4 measured",
        "distance  within  founded by the judge",
        "    0.01       1                     0",
        "    0.03       2                     0",
        "    0.06       3                     1",
    ]
    assert report([]) == "no placement the judge was asked for"
