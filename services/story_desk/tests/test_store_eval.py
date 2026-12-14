"""The store eval's runner over a scratch store: every shipped seed case through the same desk and judge."""

from typing import TYPE_CHECKING

import pytest

from primitives.errors import Unavailable
from sameness import files
from story_desk.app.store_eval import CountedModels, StoreNotEmpty, measure

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Kit, Units

pytestmark = pytest.mark.anyio

# The 9 cases of the sameness domain (`domain.yaml`). The other shipped cases (PR 2's pairs, the alias cases) share
# their store, so this test's crude model would join them across cases; the launcher's test runs every shipped case
# through the real command.
ANSWERS = {
    # The test's model calls two titles the same story when their first words match, and nothing else near.
    "release-same-twice": ("same", True),
    "release-next-occurrence": ("same", True),
    "flaw-then-fix": ("new", False),
    "council-same-in-other-words": ("new", False),
    "council-reversal": ("same", True),
    "same-subject-other-event": ("same", True),
    "alias-same-news": ("new", False),
    "page-moved-on": ("same", True),  # the same address's next revision: its story is offered
    "unrelated": ("new", False),
}


async def test_the_domain_seed_cases_are_measured_through_the_desk(units: "Units", kit: "Kit") -> None:
    cases = [case for case in files.seed_cases() if case.id in ANSWERS]
    models = kit.Models()
    counted = CountedModels(models)
    desk = kit.Desk(units, models)
    placing = kit.placing(counted, units, desk.clock)  # type: ignore[arg-type]
    measured = await measure(cases, placing=placing, units=units, counted=counted, clock=desk.clock)

    assert {each.case.id: (each.answer, each.found_first) for each in measured} == ANSWERS
    assert {each.case.id for each in measured if each.wrong_join} == {
        "release-next-occurrence",
        "council-reversal",
        "same-subject-other-event",
        "page-moved-on",
    }
    assert {each.case.id for each in measured if each.wrong_split} == {"council-same-in-other-words", "alias-same-news"}
    assert all(each.model_calls > 0 for each in measured)

    with pytest.raises(StoreNotEmpty):
        await measure(cases, placing=placing, units=units, counted=counted, clock=desk.clock)


async def test_a_model_outage_stops_the_store_eval(units: "Units", kit: "Kit") -> None:
    counted = CountedModels(kit.Models(fails="unavailable"))
    desk = kit.Desk(units)
    placing = kit.placing(counted, units, desk.clock)  # type: ignore[arg-type]
    with pytest.raises(Unavailable):
        await measure(files.seed_cases(), placing=placing, units=units, counted=counted, clock=desk.clock)
