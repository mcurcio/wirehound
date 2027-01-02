"""News first, and old items only on their turn (``domain.pace``)."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from prometheus_client import REGISTRY

from contracts.ids import ItemId
from persistence.sqlalchemy.database import Database
from story_desk.adapters.metrics import StoryDeskMetrics
from story_desk.domain.pace import Pace

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Desk, Kit, Units

pytestmark = pytest.mark.anyio

DAY = timedelta(days=1)
TO_THE_TURN = timedelta(minutes=6)
"""The test's clock starts at four minutes past the hour: with a turn every ten minutes, the next is this far off."""


@pytest.fixture
def paced(units: "Units", kit: "Kit") -> "Desk":
    return kit.Desk(units, pace=Pace(old_after=DAY, old_every=10))


async def _hold(desk: "Desk", kit: "Kit", name: str, *, hours: int = 0) -> ItemId:
    seen = kit.seen(name, read=hours)
    await desk.deliver(seen)
    await desk.deliver(kit.evidence(name, f"{name} happened | Site"))
    return seen.item_id


async def _placed(desk: "Desk") -> list[ItemId]:
    return [story.lead_item_id for story in await desk.tick()]


def test_old_items_have_every_nth_minute_and_every_minute_by_default() -> None:
    start = datetime(2026, 1, 2, 3, 0, tzinfo=UTC)
    minutes = [start + timedelta(minutes=minute) for minute in range(11)]
    tenth = Pace(old_after=DAY, old_every=10)
    assert [minute.minute for minute in minutes if tenth.news_only_since(minute) is None] == [0, 10]
    assert tenth.news_only_since(minutes[4]) == minutes[4] - DAY
    assert {Pace(old_after=DAY, old_every=1).news_only_since(minute) for minute in minutes} == {None}
    with pytest.raises(ValueError, match="1 at least"):
        Pace(old_after=DAY, old_every=0)


async def test_an_old_item_waits_for_its_turn_and_news_does_not(paced: "Desk", kit: "Kit") -> None:
    old = await _hold(paced, kit, "harbor", hours=-25)
    news = await _hold(paced, kit, "basalt", hours=-23)
    assert await _placed(paced) == [news]
    assert await _placed(paced) == []
    assert len(paced.models.placed) == 1, "nothing is asked about an old item out of turn"
    paced.clock.advance(TO_THE_TURN)
    assert await _placed(paced) == [old]


async def test_on_the_old_items_turn_untried_news_still_goes_first(paced: "Desk", kit: "Kit") -> None:
    await _hold(paced, kit, "harbor", hours=-48)
    news = await _hold(paced, kit, "basalt")
    paced.clock.advance(TO_THE_TURN)
    assert await _placed(paced) == [news]


async def test_news_that_failed_is_tried_again_before_the_backlog_and_old_items_that_failed_wait_for_their_turn(
    paced: "Desk", kit: "Kit"
) -> None:
    failed_old = await _hold(paced, kit, "harbor", hours=-48)
    paced.clock.advance(TO_THE_TURN)
    paced.models.fails = "unanswered"
    assert await _placed(paced) == []
    failed_news = await _hold(paced, kit, "basalt")
    assert await _placed(paced) == []
    paced.models.fails = None
    await _hold(paced, kit, "quay", hours=-72)
    paced.clock.advance(timedelta(minutes=1))
    assert await _placed(paced) == [failed_news], "though the old one has waited longer"
    assert await _placed(paced) == []
    paced.clock.advance(timedelta(minutes=9))
    assert len(await _placed(paced)) == 1
    assert await _placed(paced) == [failed_old]


async def test_the_gauges_tell_news_from_old(paced: "Desk", kit: "Kit", database: Database) -> None:
    await _hold(paced, kit, "harbor")
    for old_after, age, other in ((timedelta(days=36500), "news", "old"), (timedelta(hours=1), "old", "news")):
        await StoryDeskMetrics(database, old_after).refresh()
        for gauge in ("story_desk_items_to_place", "story_desk_items_without_story"):
            assert REGISTRY.get_sample_value(gauge, {"age": age}) == 1
            assert REGISTRY.get_sample_value(gauge, {"age": other}) == 0
