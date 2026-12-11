"""Which versions a title names, and when two things cannot be the same news."""

from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from checked_line.untrusted import UntrustedText
from contracts.ids import ItemId
from contracts.internal.events import ItemEvidence
from story_desk.domain.versions import Version, titles_of, told_apart, versions_named


def named(*titles: str) -> tuple[frozenset[Version], ...]:
    return tuple(versions_named(UntrustedText(title)) for title in titles)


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
        ("", set()),
    ],
)
def test_the_versions_a_title_names(title: str, versions: set[str]) -> None:
    assert versions_named(UntrustedText(title)) == versions


@given(st.text(st.sampled_from("0129.vVx-+ab$% "), max_size=200))
def test_no_title_is_told_apart_from_itself(title: str) -> None:
    assert not told_apart(named(title), named(title))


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
    assert told_apart(named(one), named(other)) is told_apart(named(other), named(one)) is apart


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
    assert told_apart(named(*titles), named("Tool 1.2.305")) is apart
    assert told_apart(named("A new Tool", "Tool 1.2.305"), named(*titles)) is apart


def test_an_items_titles_are_its_sources_and_its_pages() -> None:
    evidence = ItemEvidence(
        item_id=ItemId("ab" * 32),
        revision=1,
        source_title=UntrustedText("Tool 1.2.305"),
        source_title_since=1,
        title=UntrustedText("owner/tool v1.2"),
        text=UntrustedText("since 1.2.304"),
        readable=True,
        fetched_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    assert titles_of(evidence) == named("Tool 1.2.305", "owner/tool v1.2")
