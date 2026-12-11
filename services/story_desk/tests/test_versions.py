"""Which versions a title names, and when two things cannot be the same news."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId, SourceId
from contracts.internal.events import ItemEvidence, SourceTitle
from story_desk.domain.versions import Version, titles_of, told_apart, versions_named


def named(*titles: str) -> tuple[frozenset[Version], ...]:
    return tuple(versions_named(UntrustedText(title)) for title in titles)


def item(page: tuple[str, int], *sources: tuple[str, int]) -> ItemEvidence:
    """An item by its titles, each with the revision that brought it: its page's, and one for each source."""
    return ItemEvidence(
        item_id=ItemId("ab" * 32),
        revision=max(since for _, since in (page, *sources)),
        source_titles=tuple(
            SourceTitle(source_id=SourceId(f"source-{number}"), title=UntrustedText(title), since=since)
            for number, (title, since) in enumerate(sources)
        ),
        title=UntrustedText(page[0]),
        title_since=page[1],
        text=UntrustedText("since 1.2.1"),
        readable=True,
    )


def titled(title: str) -> ItemEvidence:
    return item(("", 1), (title, 1))


@pytest.mark.parametrize(
    ("title", "versions"),
    [
        ("Tool 1.2.305", {"1.2.305"}),
        ("owner/tool: v1.2.305 is out.", {"1.2.305"}),
        ("Release V2.0", {"2.0"}),
        ("Tool v1.2.x", {"1.2.x"}),
        ("tool@1.2.3 (2026.1.0), tool-v1.2", {"1.2.3", "2026.1.0", "1.2"}),
        ("Python 3.15.0rc2", {"3.15.0rc2"}),
        ("Python 3.15.0RC2", {"3.15.0rc2"}),
        ("Tool 1.2.3-beta.1 released", {"1.2.3-beta.1"}),
        ("Tool 1.2.3+build.5, and 1.2.4.", {"1.2.3+build.5", "1.2.4"}),
        ("OpenSSL 1.1.1w", {"1.1.1w"}),
        ("Browser 131.0.6778.85", {"131.0.6778.85"}),
        ("On 10.12.2026 at 10.0.0.1", {"10.12.2026", "10.0.0.1"}),
        ("Python 3.14, Go 1.24 and Tool 24.04 LTS", set()),
        ("Tool v5, Firefox 146, the V8 engine over ipv4", set()),
        ("Magnitude 7.1, CVSS 9.8, 4.5/5 and 4.4 stars", set()),
        ("Raises USD 1.5 billion, up 2.5%", set()),
        ("a.1.2.3, see 1.2.example.com/3.4.5 and ..1.2.3", {"3.4.5"}),
        # The judge's as well: run into other letters, or cut at a space.
        ("go1.24.1 and Python3.13.1 released, with n7.1.1 and v.1.2.3", set()),
        ("Server 10.11.0 RC8", {"10.11.0"}),
        ("", set()),
    ],
)
def test_the_versions_a_title_names(title: str, versions: set[str]) -> None:
    assert versions_named(UntrustedText(title)) == versions


TITLES = st.one_of(
    st.sampled_from(["Tool 1.2.304", "Tool 1.2.305", "Tool v1.2", "From 1.2.304 to 1.2.305", "A new Tool", ""]),
    st.text(st.sampled_from("0129.vVx-+ab$% "), max_size=50),
)
SINCE = st.tuples(TITLES, st.integers(1, 4))


@given(SINCE, st.lists(SINCE, max_size=3))
def test_no_item_is_told_apart_from_itself(page: tuple[str, int], sources: list[tuple[str, int]]) -> None:
    evidence = item(page, *sources)
    assert not told_apart(titles_of(evidence), evidence)


@pytest.mark.parametrize(
    ("one", "other", "apart"),
    [
        ("Tool 1.2.304", "Tool 1.2.305", True),
        ("Python 3.15.0rc2", "Python 3.15.0", True),
        ("OpenSSL 1.1.1v", "OpenSSL 1.1.1w", True),
        ("Tool v1.2", "Tool v1.3", True),
        ("Tool v1.2.305", "Tool 1.2.305 is out", False),
        ("Tool 1.2.304 and 1.2.305", "Tool 1.2.305", False),
        ("On 10.12.2026", "On 11.12.2026", True),
        ("1.1.1.1 is down", "8.8.8.8 is down", True),
        # The judge's, all of these:
        ("Tool 1.2", "Tool 1.2.305", False),
        ("Python 3.14", "Python 3.15", False),
        ("Firefox 145", "Firefox 146", False),
        ("Magnitude 7.1", "Magnitude 7.2", False),
        ("CVSS 9.8", "CVSS 9.9", False),
        ("4.5/5", "4.4 stars", False),
        ("USD 1.5", "USD 1.6", False),
        ("Tool", "Tool 1.2.305", False),
    ],
)
def test_two_titles_are_told_apart_by_their_versions(one: str, other: str, apart: bool) -> None:
    assert told_apart(named(one), titled(other)) is told_apart(named(other), titled(one)) is apart


@pytest.mark.parametrize(
    ("titles", "apart"),
    [
        (("Tool 1.2.304", "A new Tool"), True),
        (("From 1.2.304 to 1.2.305", "A new Tool", "Tool 1.2.304"), True),
        (("From 1.2.304 to 1.2.305", "A new Tool"), False),
        (("A new Tool",), False),
        ((), False),
    ],
)
def test_one_title_about_another_version_is_enough(titles: tuple[str, ...], apart: bool) -> None:
    assert told_apart(named(*titles), titled("Tool 1.2.305")) is apart
    assert told_apart(named("A new Tool", "Tool 1.2.305"), item(("", 1), *((title, 1) for title in titles))) is apart


OLD, NEW = "Tool 1.2.304", "Tool 1.2.305"


@pytest.mark.parametrize(
    "arrived",
    [
        item((OLD, 1), (NEW, 2)),
        item((OLD, 1), (NEW, 2), ("A new Tool", 3)),
        item((NEW, 2), (OLD, 1)),
        item((NEW, 4), (NEW, 2)),
        item(("A new Tool", 1), (OLD, 1), (NEW, 2)),
    ],
    ids=["renamed", "another-source-edited-its-title", "the-page-first", "the-page-caught-up", "a-source-that-left"],
)
def test_the_newest_title_that_names_a_version_speaks_for_an_item(arrived: ItemEvidence) -> None:
    """Its old story is another version's, and another source's story of the new one is not."""
    assert told_apart(named(OLD, OLD), arrived)
    assert not told_apart(named(NEW), arrived)


def test_the_story_an_item_founded_stays_its_own_until_another_version_comes() -> None:
    """Renamed over an unchanged page, then edited, then caught up with, and then the next one."""
    story = titles_of(item((OLD, 1), (NEW, 2)))
    assert not told_apart(story, item((OLD, 1), (NEW, 2)))
    assert not told_apart(story, item((OLD, 1), ("The Tool is out", 3)))
    assert not told_apart(story, item((NEW, 4), (NEW, 2)))
    assert told_apart(story, item((OLD, 1), ("Tool 1.2.306", 5)))


def test_titles_that_disagree_from_the_start_all_count() -> None:
    arrived = item(("Tool v1.2 documentation", 1), (NEW, 1))
    assert titles_of(arrived) == named("Tool v1.2 documentation", NEW)
    assert told_apart(named(NEW), arrived)


@pytest.mark.parametrize(
    "arrived",
    [
        item((OLD, 1), ("Tool 1.2.304, a thing", 3), (NEW, 2)),
        item(("Tool 1.2.304 | Docs", 3), (NEW, 2)),
    ],
    ids=["another-source-edited-its-title", "the-page-was-retitled"],
)
def test_a_version_brought_by_a_revision_nobody_handled_still_speaks(arrived: ItemEvidence) -> None:
    """Of the story that holds the item, every title newer than what it holds counts, not only the newest."""
    assert told_apart(named(OLD, OLD), arrived, held_at=1)
    assert not told_apart(named(OLD, OLD, NEW), arrived, held_at=2), "once it was handled, it is no news"
    assert not told_apart(named(OLD, OLD), arrived), "to a story of others the newest speaks"


@given(SINCE, st.lists(SINCE, max_size=3), st.integers(1, 4))
def test_no_item_is_told_apart_from_the_story_that_holds_all_its_titles(
    page: tuple[str, int], sources: list[tuple[str, int]], held_at: int
) -> None:
    evidence = item(page, *sources)
    assert not told_apart(titles_of(evidence), evidence, held_at=held_at)
