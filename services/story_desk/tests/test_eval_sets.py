"""Story desk's eval sets: labelled seed cases rendered as the desk asks a placement, the desk's own calls sampled with
those that offered a story first, and the code checks of an answer."""

import json
from random import Random
from uuid import UUID

from evals.sets import RecordedCall, SetItem
from models.port import SentCall
from primitives.result import Ok
from sameness import files
from sameness.bundle import read_bundle
from sameness.place import PlaceAnswer
from story_desk.app.eval_sets import (
    AGREES_WITH_LIVE,
    LABEL_AGREES,
    OFFERED,
    asked_with,
    headline_set,
    place_set,
    recorded_items,
    seed_items,
    stocked,
)
from story_desk.domain.headline import HeadlineAnswer
from story_desk.main import _headline_prompt


def SAMPLE() -> Random:
    return Random(0)  # noqa: S311 - a sample, not a secret


PROMPT = files.mechanics().place
_READ = read_bundle(files.default_bundle(), named=files.DEFAULT_VERSION)
assert isinstance(_READ, Ok)
VERSION = _READ.value
SUBJECT = "00000000-0000-0000-0000-00000000000a"


def seeds() -> list[SetItem]:
    return seed_items(files.seed_cases(), 4, PROMPT, VERSION)


def place(answer: dict[str, object]) -> PlaceAnswer:
    return PlaceAnswer.model_validate({"answer": answer})


def test_four_seed_cases_of_each_label_are_rendered_as_the_desk_asks() -> None:
    items = seeds()
    assert [each.expected["label"] for each in items] == ["same"] * 4 + ["follows"] * 4 + ["new"] * 4
    first = items[0]
    data = json.loads(first.call.data)
    (candidate,) = data["candidates"]
    assert candidate["id"] == first.expected["story"]
    assert data["examples"] == []
    assert first.call.instructions.startswith(PROMPT.text.rstrip())
    assert seeds() == items, "a rendered case never changes"


def test_a_labelled_answer_is_checked_against_its_label() -> None:
    item = seeds()[0]  # labelled same
    story = item.expected["story"]
    check = place_set(PROMPT, VERSION).checks
    joined = place({"verdict": "same", "story_id": story, "subjects": []})
    founded = place(
        {"verdict": "new", "subjects": [], "happening": "x", "occurrence": None, "happened_at": None, "follows": None}
    )
    assert {name: kept for name, kept, _ in check(item.call, item.expected, joined)} == {
        OFFERED: True,
        LABEL_AGREES: True,
    }
    assert (LABEL_AGREES, False) in [(name, kept) for name, kept, _ in check(item.call, item.expected, founded)]


def test_a_story_or_subject_not_offered_is_caught() -> None:
    item = seeds()[0]
    other = str(UUID(int=7))
    answer = place(
        {"verdict": "same", "story_id": other, "subjects": [{"kind": "known", "subject_id": SUBJECT, "alias": None}]}
    )
    ((name, kept, comment), *_) = place_set(PROMPT, VERSION).checks(item.call, item.expected, answer)
    assert (name, kept) == (OFFERED, False)
    assert other in (comment or "")
    assert SUBJECT in (comment or "")


def recorded(index: int, *, candidates: bool, reply: str = "{}") -> RecordedCall:
    data = {"report": {}, "candidates": [{"id": str(UUID(int=index))}] if candidates else []}
    return RecordedCall(id=f"o{index}", trace_id=f"t{index}", call=SentCall("i", json.dumps(data)), reply=reply)


def test_the_desks_placements_are_sampled_with_offered_stories_first() -> None:
    calls = [recorded(n, candidates=n < 10) for n in range(30)]
    picked = recorded_items(calls, 12, SAMPLE(), prefer_candidates=True)
    assert len(picked) == 12
    assert sum(1 for each in picked if json.loads(each.call.data)["candidates"]) == 8
    assert picked[0].source_observation_id is not None
    assert recorded_items(calls, 12, SAMPLE(), prefer_candidates=True) == picked


def test_a_recorded_answer_is_a_reference_not_a_label() -> None:
    live = {"answer": {"verdict": "same", "story_id": str(UUID(int=1)), "subjects": []}}
    (item,) = recorded_items(
        [recorded(1, candidates=True, reply=json.dumps(live))], 1, SAMPLE(), prefer_candidates=True
    )
    agrees = place({"verdict": "same", "story_id": str(UUID(int=1)), "subjects": []})
    found = {name: kept for name, kept, _ in place_set(PROMPT, VERSION).checks(item.call, item.expected, agrees)}
    assert found == {OFFERED: True, AGREES_WITH_LIVE: True}
    bars = {bar.score for bar in place_set(PROMPT, VERSION).bars}
    assert AGREES_WITH_LIVE not in bars


def test_a_headline_is_checked_by_the_headline_rules() -> None:
    call = SentCall("i", json.dumps({"title_1": "Tidewater 4.2 released", "seen": "2026-01-05T12:00:00+00:00"}))
    check = headline_set(_headline_prompt()).checks
    kept = HeadlineAnswer.model_validate({"headline": "Tidewater 4.2 released", "opening": [], "key_points": []})
    broken = HeadlineAnswer.model_validate({"headline": "Tidewater 4.3 released?", "opening": [], "key_points": []})
    assert check(call, {}, kept) == [("headline_rules", True, None)]
    assert check(call, {}, broken) == [("headline_rules", False, "question, figures")]


def test_only_the_desks_calls_asked_with_the_sets_prompt_and_judge_version_are_taken() -> None:
    asked, older = SentCall(f"{PROMPT.text.rstrip()}\n\nguide", "{}"), SentCall("an older prompt", "{}")
    calls = [
        RecordedCall("a", "t", asked, "{}", {"prompt_version": PROMPT.version, "version": VERSION.fingerprint}),
        RecordedCall("b", "t", older, "{}", {"prompt_version": "older", "version": VERSION.fingerprint}),
        RecordedCall("c", "t", asked, "{}", {"prompt_version": PROMPT.version, "version": "other"}),
    ]
    assert [each.id for each in asked_with(calls, PROMPT, VERSION)] == ["a"]
    assert [each.id for each in asked_with(calls, PROMPT)] == ["a", "c"]
    assert stocked(calls, asked_with(calls, PROMPT, VERSION)) == (
        f"1 of 3 recorded calls asked with this set's prompt; others: 1 with older {VERSION.fingerprint}, "
        f"1 with {PROMPT.version} other"
    )


def test_a_call_whose_trace_names_no_prompt_version_is_taken_by_what_it_was_sent() -> None:
    calls = [RecordedCall("a", "t", SentCall(f"{PROMPT.text.rstrip()}\n\nschema", "{}"), "{}", {})]
    assert [each.id for each in asked_with(calls, PROMPT)] == ["a"]


def test_a_place_sets_name_holds_both_fingerprints_short_and_without_their_kind() -> None:
    name = place_set(PROMPT, VERSION).name
    assert name == f"story-desk/place {PROMPT.version[7:15]} {VERSION.fingerprint[7:15]}"
    assert "sha256" not in name
