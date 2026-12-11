"""The measurement of the judgement: what counts as a wrong join and a wrong split, and the file of pairs."""

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from pydantic import BaseModel

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from models.port import JudgeTask, ModelError, PromptRef, Vector
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result
from story_desk.adapters.pair_file import PairFileError, load_pairs
from story_desk.app.evaluation import Measured, Pair, measure, report
from story_desk.app.judges import Judges
from story_desk.domain.headline import HeadlineAnswer
from story_desk.domain.placement import Development, New, Same, SameStoryAnswer

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 1, 2, tzinfo=UTC)
PAIRS = Path(__file__).parents[1] / "evaluation/pairs.yaml"


def pair(name: str, label: str, first: str, second: str) -> str:
    return (
        f"- id: {name}\n  label: {label}\n"
        f"  first: {{title: {first}, text: a text, link: 'https://example.com/{name}'}}\n"
        f"  second: {{title: {second}, text: '', link: 'https://example.org/{name}'}}\n"
    )


def pairs(tmp_path: Path, *listed: str) -> tuple[Pair, ...]:
    file = tmp_path / "pairs.yaml"
    file.write_text("".join(listed), encoding="utf-8")
    return load_pairs(file)


class Models:
    """Means by the first word; says of a second title what its last word is, about the story its first word names."""

    def __init__(self, fails: ModelError | None = None) -> None:
        self.fails = fails

    async def embed(self, texts: Sequence[UntrustedText]) -> Result[tuple[Vector, ...], ModelError]:
        if self.fails == "unavailable":
            return Err(self.fails)
        place = {"one": 0, "two": 1, "three": 2}
        words = [text.untrusted_str().split()[0] for text in texts]
        return Ok(tuple(tuple(float(axis == place[word]) for axis in range(3)) for word in words))

    async def judge[A: BaseModel](self, task: JudgeTask[A]) -> Result[A, ModelError]:
        if self.fails:
            return Err(self.fails)
        title = task.data["title_1"]
        assert isinstance(title, UntrustedText)
        if task.answer is HeadlineAnswer:
            return Ok(cast("A", HeadlineAnswer(headline=title, summary=())))
        story = cast("tuple[StoryId, ...]", task.data["offered"])[0]
        said: dict[str, Same | Development | New] = {
            "same": Same(story_id=story),
            "next": Development(follows=story),
            "other": New(),
        }
        return Ok(cast("A", SameStoryAnswer(answer=said[title.untrusted_str().split()[-1]])))


async def measured(tmp_path: Path, models: Models, *listed: str, nearest_k: int = 5) -> tuple[Measured, ...]:
    prompt = PromptRef("a-prompt", "1", "")
    judges = Judges(models=models, same_story_prompt=prompt, headline_prompt=prompt)
    return await measure(pairs(tmp_path, *listed), judges, nearest_k=nearest_k, max_distance=0.35, now=NOW)


async def test_wrong_joins_and_wrong_splits_are_told_by_pair(tmp_path: Path) -> None:
    found = await measured(
        tmp_path,
        Models(),
        pair("right", "same", "one", "one same"),
        pair("lost", "development", "two", "two same"),
        pair("repeated", "same", "three", "three next"),
        pair("strayed", "same", "one far", "two same"),
        pair("apart", "new", "two far", "three other"),
    )
    assert [(each.pair.id, each.answer) for each in found] == [
        ("right", "same"),
        ("lost", "same"),
        ("repeated", "development"),
        ("strayed", "same as lost"),
        ("apart", "new"),
    ]
    assert [each.pair.id for each in found if each.wrong_join] == ["lost", "strayed"]
    assert [each.pair.id for each in found if each.wrong_split] == ["repeated"]
    assert [each.distance for each in found] == [0, 0, 0, 1, 1]
    assert [each.rank for each in found][:3] == [1, 1, 1]

    shown = report(found, judge_model="judge-1", embed_model="embed-1", settings="nearest_k 5")
    assert "judge judge-1, embeddings embed-1, nearest_k 5, 5 pairs" in shown
    assert "wrong join   lost: development, judged same\n" in shown
    assert "wrong join   strayed: same, judged same as lost\n" in shown
    assert "wrong split  repeated: same, judged development\n" in shown
    assert "2 wrong joins (news lost), 1 wrong splits (news repeated)" in shown


async def test_a_story_too_far_away_is_not_offered(tmp_path: Path) -> None:
    (found,) = await measured(tmp_path, Models(), pair("far", "same", "one", "two same"))
    assert (found.answer, found.wrong_split) == ("new", True)


async def test_two_versions_are_judged_as_the_service_judges_them(tmp_path: Path) -> None:
    (found,) = await measured(tmp_path, Models(), pair("v", "development", "one 1.2.304", "one 1.2.305 same"))
    assert found.answer == "development"


async def test_an_endpoint_that_is_down_ends_the_measurement(tmp_path: Path) -> None:
    with pytest.raises(Unavailable):
        await measured(tmp_path, Models("unavailable"), pair("a", "same", "one", "one same"))


async def test_no_answer_is_told_and_counts_as_no_join(tmp_path: Path) -> None:
    (found,) = await measured(tmp_path, Models("refused"), pair("a", "same", "one", "one same"))
    assert (found.answer, found.wrong_join, found.wrong_split) == ("model-refused", False, True)


def test_the_labelled_pairs_are_what_the_numbers_need() -> None:
    labels = Counter(each.label for each in load_pairs(PAIRS))
    assert labels.total() >= 40
    assert min(labels[label] for label in ("same", "development", "new")) >= 10


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "valid tuple"),
        ("[]", "no pairs"),
        ("- [", "not YAML, line 1"),
        ("- {id: a}", "0.first: Field required"),
        (pair("a", "maybe", "x", "y"), "0.label"),
        (pair("a", "same", "x", "y") * 2, "one id"),
        (pair("a", "same", "x", "y") + pair("b", "same", "x", "y").replace(".com/b", ".com/a"), "one link"),
        (pair("a", "same", "x", "y").replace("https", "http"), "0.first.link"),
    ],
    ids=["empty", "none", "not-yaml", "half", "label", "one-id", "one-link", "link"],
)
def test_a_bad_file_of_pairs_is_refused(tmp_path: Path, text: str, problem: str) -> None:
    with pytest.raises(PairFileError, match=problem):
        pairs(tmp_path, text)
    with pytest.raises(PairFileError, match="cannot be read"):
        load_pairs(tmp_path / "missing.yaml")
