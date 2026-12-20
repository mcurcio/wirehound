"""The tracer: real item revisions through Story desk on the sameness judge, its records on Postgres, one at a time."""

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from checked_line.line import CheckedLine, check_line
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, StoryId
from contracts.internal.events import ItemEvidence, ItemSeen, StoryChanged
from contracts.published import CitedLine, Summary
from events.handler import Stale
from models.port import JudgeDatum, JudgeTask, ModelError
from persistence.sqlalchemy.database import Database
from primitives.result import Err, Ok, Result
from sameness import files
from sameness.place import NewAnswer, PlaceAnswer, SameAnswer
from sameness.readings import (
    GradedPair,
    KnownSubject,
    NewSubject,
    PairId,
    ReportReading,
    StoryDescription,
    StoryReading,
)
from sameness.rendering import example_datum
from sameness.version import ExampleSet, Guide, JudgeVersion
from story_desk.adapters.repositories import SqlPlacementLog
from story_desk.adapters.tables import PlacementRow, StoryVectorRow, SubjectAliasRow
from story_desk.app.placing import Decision, Judged
from story_desk.app.versions import take_up
from story_desk.domain.headline import ANY_ITEM_EVENT
from story_desk.domain.identity import story_id_of
from story_desk.domain.story import Story, next_version
from story_desk.ports import ReadyItem

if TYPE_CHECKING:
    from services.story_desk.tests.conftest import Desk, Kit, Units

pytestmark = pytest.mark.anyio


def _line(text: str) -> CheckedLine:
    checked = check_line(UntrustedText(text))
    assert isinstance(checked, Ok)
    return checked.value


async def placements(database: Database) -> list[PlacementRow]:
    async with database.sessions() as session:
        return list(await session.scalars(select(PlacementRow).order_by(PlacementRow.position)))


def _example(kit: "Kit") -> GradedPair:
    lead = ReportReading(titles=(UntrustedText("Harbor DB 3.1 released"),), text=None, readable=False, seen=kit.now)
    a = StoryReading(story_id=StoryId(UUID(int=1)), subjects=(), happening=UntrustedText("3.1 is out"), lead=lead)
    return GradedPair(
        pair_id=PairId("pair-1"), a=a, b=lead, grade="same-news", graded_by="a grader", graded_at=kit.now, source=None
    )


async def test_an_item_is_founded_and_joined_and_each_placement_is_recorded_whole(
    database: Database, kit: "Kit"
) -> None:
    version = JudgeVersion(Guide("Same event, same news."), ExampleSet((_example(kit),)))
    units: Units = kit.scopes(database)
    await take_up(units, version)
    plain, seen, evidence = kit.plain, kit.seen, kit.evidence

    def judged(asked: dict[str, JudgeDatum]) -> SameAnswer | NewAnswer:
        candidates = cast("list[dict[str, Any]]", plain(asked["candidates"]))
        subjects = cast("list[dict[str, Any]]", plain(asked["subjects"]))
        if not candidates:
            return kit.founds().model_copy(update={"subjects": (NewSubject(name=UntrustedText("Quillmark")),)})
        alias = KnownSubject(subject_id=subjects[0]["id"], alias=UntrustedText("QM"))
        return SameAnswer(verdict="same", story_id=candidates[0]["id"], subjects=(alias,))

    desk = kit.Desk(units, kit.Models(verdict=judged), version=version)
    first, second = seen("one"), seen("two")
    assert await desk.take(first) == [], "half an item is only held"
    (founded,) = await desk.take(evidence("one", "Quillmark 4.2 released | Site", text="It is out."))

    story = await desk.story_of(first.item_id)
    assert story is not None
    assert founded.story_id == story.story_id == story_id_of(first.item_id, 1, held=False)
    assert story.description.happening == UntrustedText("Something happened")
    assert story.description.written_under == version.guide.fingerprint
    assert founded.headline == story.telling.words.headline
    (subject,) = story.subjects

    (asked,) = desk.models.placed
    assert plain(asked.data["examples"]) == [plain(example_datum(_example(kit)))]
    (record,) = await placements(database)
    assert asked.about["placement"] == str(record.placement_id), "the trace names the placement"
    (told,) = desk.models.told_about
    assert told["placement"] == asked.about["placement"], "the words share the placement's trace"
    assert told["item"] == first.item_id, "and its session"
    expected: dict[str, object] = {
        "item_id": first.item_id,
        "revision": 1,
        "outcome": "founded",
        "story_id": story.story_id,
        "follows": None,
        "cause": "arrived",
        "judge_prompt": files.mechanics().place.version,
        "judge_model": "judge-1",
        "judge_version": version.fingerprint,
        "guide": version.guide.fingerprint,
        "example_set": version.examples.fingerprint,
        "examples_read": ["pair-1"],
        "finder": kit.finder.fingerprint,
        "finder_mark": 0,
        "offered_stories": [],
        "offered_subjects": [],
        "offered_descriptions": [],
        "subjects": [{"kind": "new", "name": "Quillmark"}],
    }
    assert {name: getattr(record, name) for name in expected} == expected
    assert record.created_by.startswith("story-desk/event:")

    await desk.take(second)
    (joined,) = await desk.take(evidence("two", "Quillmark ships 4.2 | Elsewhere", text="Out now."))
    assert joined.story_id == story.story_id
    assert {member.item_id for member in joined.members} == {first.item_id, second.item_id}
    _, record = await placements(database)
    expected |= {
        "item_id": second.item_id,
        "outcome": "joined",
        "finder_mark": 1,
        "offered_stories": [str(story.story_id)],
        "offered_subjects": [str(subject)],
        "offered_descriptions": [story.description.fingerprint],
        "subjects": [{"kind": "known", "subject_id": str(subject), "alias": "QM"}],
    }
    assert {name: getattr(record, name) for name in expected} == expected
    async with database.sessions() as session:
        assert list(await session.scalars(select(SubjectAliasRow.alias))) == ["QM"]


async def _ready(desk: "Desk", kit: "Kit", name: str) -> tuple[ReadyItem, StoryId | None]:
    async def at(scope: Any) -> tuple[ReadyItem, StoryId | None]:
        item = await scope.held.ready(kit.seen(name).item_id)
        assert item is not None
        return item, await scope.stories.story_of_item(item.item_id)

    return await desk.look(at)


async def test_two_near_duplicates_decided_together_end_in_one_story(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    halves = [kit.evidence("one", "Basalt shuts its bridge"), kit.evidence("two", "Basalt shuts its bridge!")]
    await desk.told(kit.seen("one"), kit.seen("two"))

    async def hold(scope: Any) -> None:
        for half in halves:
            await scope.held.hold_evidence(half)

    await desk.look(hold)
    one = await desk.placing.decide(*await _ready(desk, kit, "one"))
    two = await desk.placing.decide(*await _ready(desk, kit, "two"))
    assert one.candidates.stories == two.candidates.stories == (), "neither saw the other"
    assert isinstance(two.outcome, Judged)

    founded = await desk.units.run(kit.operator, lambda scope: desk.placing.commit(scope, one))
    assert not isinstance(founded, Stale)
    stale = await desk.units.run(kit.operator, lambda scope: desk.placing.commit(scope, two))
    assert isinstance(stale, Stale), "the finder would offer the first one's story now"

    again = await desk.placing.decide(*await _ready(desk, kit, "two"))
    assert again.candidates.stories == (founded[0].story_id,)
    joined = await desk.units.run(kit.operator, lambda scope: desk.placing.commit(scope, again))
    assert not isinstance(joined, Stale)
    assert [story.story_id for story in joined] == [founded[0].story_id]
    assert {row.story_id for row in await placements(database)} == {founded[0].story_id}


async def test_a_held_items_new_revision_is_judged_with_its_story_and_joins_it(desk: "Desk", kit: "Kit") -> None:
    plain, item = kit.plain, kit.seen("one")
    (founded,) = await desk.told(item, kit.evidence("one", "Tarnfield CLI 1.8 released"))

    def same_as_offered(asked: dict[str, JudgeDatum]) -> SameAnswer | NewAnswer:
        (story,) = cast("list[dict[str, Any]]", plain(asked["candidates"]))
        return SameAnswer(verdict="same", story_id=story["id"], subjects=())

    desk.models.verdict = same_as_offered
    await desk.take(kit.evidence("one", "Release notes moved", revision=2, text="Another text"))
    asked = desk.models.placed[-1]
    report = cast("dict[str, Any]", plain(asked.data["report"]))
    assert report["titles"] == ["Release notes moved"]
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert story.story_id == founded.story_id, "offered though nothing near"
    assert [(member.item_id, member.revision) for member in story.members] == [(item.item_id, 2)]


async def test_a_new_revision_judged_new_follows_nothing_the_judge_did_not_name(desk: "Desk", kit: "Kit") -> None:
    item = kit.seen("one")
    (founded,) = await desk.told(item, kit.evidence("one", "Pinecrest poll, week 14"))
    desk.models.verdict = lambda asked: kit.founds()
    (second,) = await desk.take(kit.evidence("one", "Pinecrest poll, week 15", revision=2))
    offered = cast("list[dict[str, Any]]", kit.plain(desk.models.placed[-1].data["candidates"]))
    assert [story["id"] for story in offered] == [str(founded.story_id)], "the holding story is offered"
    assert second.story_id == story_id_of(item.item_id, 2, held=True) != founded.story_id
    assert second.follows is None, "no story follows another by its address"
    held = await desk.story_of(item.item_id)
    assert held is not None
    assert held.description == StoryDescription(
        subjects=(), happening=UntrustedText("Something happened"), written_under=kit.version.guide.fingerprint
    )


async def _hold(desk: "Desk", *halves: ItemSeen | ItemEvidence) -> None:
    async def hold(scope: Any) -> None:
        for half in halves:
            if isinstance(half, ItemSeen):
                await scope.held.hold_sighting(half)
            else:
                await scope.held.hold_evidence(half)

    await desk.look(hold)


async def _commit(desk: "Desk", kit: "Kit", decision: Decision) -> list[Story] | Stale:
    return await desk.units.run(kit.operator, lambda scope: desk.placing.commit(scope, decision))


async def test_a_decision_is_stale_once_a_newer_revision_of_its_item_arrives(desk: "Desk", kit: "Kit") -> None:
    await _hold(desk, kit.seen("one"), kit.evidence("one", "Larchmont opens a depot"))
    decision = await desk.placing.decide(*await _ready(desk, kit, "one"))
    await _hold(desk, kit.evidence("one", "Larchmont opens a depot, and a second", revision=2))
    assert isinstance(await _commit(desk, kit, decision), Stale)
    assert await desk.story_of(kit.seen("one").item_id) is None


async def test_a_decision_is_stale_once_its_revision_is_given_up(desk: "Desk", kit: "Kit") -> None:
    await _hold(desk, kit.seen("one"), kit.evidence("one", "Larchmont opens a depot"))
    decision = await desk.placing.decide(*await _ready(desk, kit, "one"))
    for _ in range(2):  # the desk's bound is 2 attempts
        await desk.look(
            lambda scope: scope.waiting.failed(decision.item.revision.subject, "judge-model-malformed", ANY_ITEM_EVENT)
        )
    assert isinstance(await _commit(desk, kit, decision), Stale)
    assert await desk.story_of(kit.seen("one").item_id) is None


async def test_a_decision_is_stale_once_another_story_holds_its_item(desk: "Desk", kit: "Kit") -> None:
    (founded,) = await desk.told(kit.seen("one"), kit.evidence("one", "Tarnfield CLI 1.8 released"))
    await _hold(desk, kit.evidence("one", "Tarnfield CLI 1.8 released, notes", revision=2))
    item, held_story = await _ready(desk, kit, "one")
    assert held_story == founded.story_id
    decision = await desk.placing.decide(item, None)  # read before the first revision's placement committed
    assert isinstance(await _commit(desk, kit, decision), Stale)


async def test_the_record_names_the_descriptions_the_judge_was_shown(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    (founded,) = await desk.told(kit.seen("one"), kit.evidence("one", "Basalt shuts its bridge"))
    shown = await desk.story_of(kit.seen("one").item_id)
    assert shown is not None
    await _hold(desk, kit.seen("two"), kit.evidence("two", "Basalt shuts its bridge for good"))
    decision = await desk.placing.decide(*await _ready(desk, kit, "two"))
    assert [story.story_id for story in decision.offered] == [founded.story_id]

    async def rewrite(scope: Any) -> None:  # as a later guide may rewrite a description
        story = await scope.stories.get(founded.story_id)
        description = story.description.model_copy(update={"happening": UntrustedText("Something else happened")})
        moved = replace(story, description=description, revision=next_version(story.revision, kit.now))
        assert await scope.stories.save(moved, over=story.revision) == "saved"

    await desk.look(rewrite)
    joined = await _commit(desk, kit, decision)
    assert not isinstance(joined, Stale)
    _, record = await placements(database)
    assert record.offered_descriptions == [shown.description.fingerprint], "as shown, not as found at commit"


async def test_while_one_placement_commits_no_other_can(database: Database) -> None:
    """``placements.one_at_a_time`` keeps a second transaction waiting until the first ends: without it, two commits
    re-check their finders at once, see neither the other's story, and found two."""
    async with database.sessions() as first, first.begin():
        await SqlPlacementLog(first).one_at_a_time()
        async with database.sessions() as second, second.begin():
            await second.execute(text("SET LOCAL lock_timeout = '50ms'"))  # Postgres's own: a wait it gives up
            with pytest.raises(DBAPIError) as waited:
                await SqlPlacementLog(second).one_at_a_time()
            assert isinstance(waited.value.orig, LockNotAvailable)
    async with database.sessions() as after, after.begin():
        await after.execute(text("SET LOCAL lock_timeout = '50ms'"))
        await SqlPlacementLog(after).one_at_a_time()


def _the_only_story(kit: "Kit") -> Callable[[dict[str, JudgeDatum]], SameAnswer | NewAnswer]:
    def same(asked: dict[str, JudgeDatum]) -> SameAnswer | NewAnswer:
        (story,) = cast("list[dict[str, Any]]", kit.plain(asked["candidates"]))
        return SameAnswer(verdict="same", story_id=story["id"], subjects=())

    return same


async def test_a_founded_storys_words_and_picture_stay_when_its_lead_is_read_again_and_its_record_is_quiet(
    desk: "Desk", kit: "Kit"
) -> None:
    item = kit.seen("one")
    (founded,) = await desk.told(item, kit.evidence("one", "Tarnfield CLI 1.8 released", text="It is out.", image="1"))
    assert _image(founded) == kit.picture("1")
    assert founded.summary == Summary(opening=(CitedLine(line=_line("About Tarnfield CLI 1.8 released")),))
    assert founded.lead.readable

    desk.models.verdict = _the_only_story(kit)
    again = kit.evidence("one", "Tarnfield CLI 1.8 released", revision=2, text="It is out, with notes.", image="1")
    (quiet,) = await desk.take(again)
    assert (quiet.version, quiet.told_at, quiet.pictures) == (founded.version, founded.told_at, founded.pictures)
    assert quiet.revision > founded.revision, "a new record: the member is at its new revision"
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert [member.revision for member in story.members] == [2]
    assert (story.telling.words.headline, story.telling.words.summary) == (founded.headline, founded.summary)
    assert story.telling.lead == founded.lead


async def _lead_vector(database: Database, story_id: StoryId) -> list[float]:
    async with database.sessions() as session:
        held = await session.scalar(select(StoryVectorRow.vector).where(StoryVectorRow.story_id == story_id))
    assert held is not None
    return list(held)


async def test_a_lead_read_for_the_first_time_tells_its_story_anew_with_its_picture(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    item = kit.seen("one")
    (founded,) = await desk.told(item, kit.evidence("one", "Harbor DB 3.1 released", readable=False))
    assert (founded.summary, founded.lead.readable, _image(founded)) == (None, False, None)
    before = await _lead_vector(database, founded.story_id)

    desk.models.verdict = _the_only_story(kit)
    read = kit.evidence("one", "Quay ships Harbor DB 3.1", revision=2, text="Quay text", image="harbor")
    (told,) = await desk.take(read)
    assert told.story_id == founded.story_id
    assert told.headline == "Quay ships Harbor DB 3.1"
    assert told.summary == Summary(opening=(CitedLine(line=_line("About Quay ships Harbor DB 3.1")),))
    assert (told.lead.readable, _image(told)) == (True, kit.picture("harbor"))
    story = await desk.story_of(item.item_id)
    assert story is not None
    assert (story.telling.reading.titles[0], story.telling.reading.readable) == (read.title, True)
    assert await _lead_vector(database, founded.story_id) != before, "the finder holds the lead's new vector"


async def test_a_decision_with_words_is_stale_once_its_story_got_its_words_elsewhere(desk: "Desk", kit: "Kit") -> None:
    (founded,) = await desk.told(kit.seen("one"), kit.evidence("one", "Harbor DB 3.1 released", readable=False))
    await _hold(desk, kit.evidence("one", "Harbor DB 3.1 released", revision=2, text="The text"))
    decision = await desk.placing.decide(*await _ready(desk, kit, "one"))
    assert isinstance(decision.outcome, Judged)
    assert decision.outcome.words is not None

    async def told_elsewhere(scope: Any) -> None:  # as another revision giving it its words would
        story = await scope.stories.get(founded.story_id)
        telling = replace(story.telling, lead=story.telling.lead.model_copy(update={"readable": True}))
        moved = replace(story, telling=telling, revision=next_version(story.revision, kit.now))
        assert await scope.stories.save(moved, over=story.revision) == "saved"

    await desk.look(told_elsewhere)
    stale = await _commit(desk, kit, decision)
    assert isinstance(stale, Stale)
    assert "words" in stale.reason
    story = await desk.story_of(kit.seen("one").item_id)
    assert story is not None
    assert story.telling.words.summary is None


def _the_first_offered(kit: "Kit") -> Callable[[dict[str, JudgeDatum]], SameAnswer | NewAnswer]:
    def same(asked: dict[str, JudgeDatum]) -> SameAnswer | NewAnswer:
        offered = cast("list[dict[str, Any]]", kit.plain(asked["candidates"]))
        return SameAnswer(verdict="same", story_id=offered[0]["id"], subjects=()) if offered else kit.founds()

    return same


async def _founded_unreadable(desk: "Desk", kit: "Kit") -> StoryChanged:
    """A story founded by an item behind a sign-in wall, about Harbor (a subject, so an item naming it is offered the
    story); later items are judged the same news as the first story offered."""
    desk.models.verdict = lambda asked: kit.founds().model_copy(
        update={"subjects": (NewSubject(name=UntrustedText("Harbor")),)}
    )
    (founded,) = await desk.told(kit.seen("one"), kit.evidence("one", "Harbor DB 3.1 released", readable=False))
    assert (founded.summary, founded.lead.readable) == (None, False)
    desk.models.verdict = _the_first_offered(kit)
    return founded


def _elsewhere(name: str, kit: "Kit") -> ItemSeen:
    return kit.seen(name).model_copy(update={"publisher": Host("elsewhere.example")})


async def test_a_story_whose_lead_cannot_be_read_takes_its_words_from_the_first_readable_item_to_join(
    desk: "Desk", kit: "Kit", database: Database
) -> None:
    founded = await _founded_unreadable(desk, kit)
    before = await _lead_vector(database, founded.story_id)
    joiner = _elsewhere("two", kit)
    await desk.take(joiner)
    (told,) = await desk.take(kit.evidence("two", "Quay ships Harbor DB 3.1", text="Quay text", image="quay"))
    assert told.story_id == founded.story_id
    assert told.lead_item_id == joiner.item_id
    assert told.lead.url == joiner.link
    assert told.lead.publisher == Host("elsewhere.example")
    assert (told.lead.readable, _image(told)) == (True, kit.picture("quay"))
    assert told.headline == "Quay ships Harbor DB 3.1"
    assert told.summary == Summary(opening=(CitedLine(line=_line("About Quay ships Harbor DB 3.1")),))
    assert [member.item_id for member in told.members] == [founded.lead_item_id, joiner.item_id], "still a report"
    assert await _lead_vector(database, founded.story_id) != before, "the finder holds the new lead's vector"


async def test_a_member_showing_a_known_picture_joins_quietly(desk: "Desk", kit: "Kit") -> None:
    """RS6 criterion 1 through the desk: one more member and carrier, the same told version."""
    founded = await _founded_unreadable(desk, kit)
    (told,) = await desk.told(
        kit.seen("two"), kit.evidence("two", "Quay ships Harbor DB 3.1", text="Quay text", image="quay")
    )
    (quiet,) = await desk.told(_elsewhere("three", kit), kit.evidence("three", "Harbor 3.1 is out", image="quay"))
    assert quiet.story_id == founded.story_id
    assert (quiet.version, quiet.told_at, quiet.headline) == (told.version, told.told_at, told.headline)
    assert quiet.revision > told.revision
    assert quiet.member_count == 3
    (picture,) = quiet.pictures
    assert [carrier.publisher for carrier in picture.carried_by] == [Host("example.com"), Host("elsewhere.example")]


async def test_once_its_lead_can_be_read_a_later_readable_item_joins_without_changing_the_words(
    desk: "Desk", kit: "Kit"
) -> None:
    founded = await _founded_unreadable(desk, kit)
    (told,) = await desk.told(
        kit.seen("two"), kit.evidence("two", "Quay ships Harbor DB 3.1", text="Quay text", image="quay")
    )
    (later,) = await desk.told(
        kit.seen("three"), kit.evidence("three", "Quay adds replication", text="More", image="later")
    )
    offered = cast("list[dict[str, Any]]", kit.plain(desk.models.placed[-1].data["candidates"]))
    assert [story["id"] for story in offered] == [str(founded.story_id)], "near the new lead's text"
    assert later.story_id == founded.story_id
    assert len(later.members) == 3
    assert (later.lead_item_id, later.lead, later.headline, later.summary) == (
        told.lead_item_id,
        told.lead,
        told.headline,
        told.summary,
    )


async def test_a_held_member_read_again_readable_becomes_the_lead_of_a_story_whose_lead_cannot_be_read(
    desk: "Desk", kit: "Kit"
) -> None:
    founded = await _founded_unreadable(desk, kit)
    member = kit.seen("two")
    (joined,) = await desk.told(member, kit.evidence("two", "Harbor DB 3.1 is out", readable=False))
    assert (joined.lead_item_id, joined.headline) == (founded.lead_item_id, founded.headline), "no words to give"

    read = kit.evidence("two", "Quay ships Harbor DB 3.1", revision=2, text="Quay text", image="quay")
    (told,) = await desk.take(read)
    assert told.lead_item_id == member.item_id
    assert (told.lead.readable, _image(told)) == (True, kit.picture("quay"))
    assert told.headline == "Quay ships Harbor DB 3.1"
    assert [(each.item_id, each.revision) for each in told.members] == [
        (founded.lead_item_id, 1),
        (member.item_id, 2),
    ]


async def test_past_the_words_bound_the_first_readable_item_still_becomes_the_lead_with_its_titles_words(
    desk: "Desk", kit: "Kit", monkeypatch: pytest.MonkeyPatch
) -> None:
    founded = await _founded_unreadable(desk, kit)
    judge = desk.models.judge

    async def no_words(task: JudgeTask[Any]) -> Result[Any, ModelError]:
        return await judge(task) if task.answer is PlaceAnswer else Err("malformed")

    monkeypatch.setattr(desk.models, "judge", no_words)
    joiner = kit.seen("two")
    assert await desk.told(joiner, kit.evidence("two", "Quay ships Harbor DB 3.1 | Site", image="quay")) == []
    (told,) = await desk.take(kit.seen("two", read=1))  # the second attempt is the bound
    assert told.story_id == founded.story_id
    assert told.lead_item_id == joiner.item_id
    assert (told.lead.readable, _image(told)) == (True, kit.picture("quay"))
    assert (told.headline, told.summary) == ("Quay ships Harbor DB 3.1", None)


def _image(told: Any) -> object:
    """The one picture a story told from its lead shows, or ``None``."""
    return told.pictures[0].url if told.pictures else None
