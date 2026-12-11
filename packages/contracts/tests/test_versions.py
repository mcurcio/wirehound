"""Which versions a title names, and when two titles cannot be the same news."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from checked_line.untrusted import UntrustedText
from contracts.versions import told_apart, versions_named


def named(title: str) -> set[tuple[int, ...]]:
    return set(versions_named(UntrustedText(title)))


@pytest.mark.parametrize(
    ("title", "versions"),
    [
        ("Tool 1.2.305", {(1, 2, 305)}),
        ("owner/tool: v1.2.305 is out.", {(1, 2, 305)}),
        ("Release V2.0", {(2, 0)}),
        ("Tool v5", {(5,)}),
        ("Tool v5, the fast one", {(5,)}),
        ("GPT-5.1 and tool@1.2.3 (2026.1.0)", {(5, 1), (1, 2, 3), (2026, 1, 0)}),
        ("Python 3.13.0rc1", {(3, 13, 0)}),
        ("Python 3.14b2", {(3, 14)}),
        ("Tool 1.2.3-beta.4 released", {(1, 2, 3)}),
        ("Tool 1.2.3+build.5", {(1, 2, 3)}),
        ("Tool 1.2.x", {(1, 2)}),
        ("OpenSSL 1.1.1w", {(1, 1, 1)}),
        ("Browser 131.0.6778.85", {(131, 0, 6778, 85)}),
        ("From 1.2 to 1.3", {(1, 2), (1, 3)}),
        ("Tool 24.04 LTS", {(24, 4)}),
        ("Tool 1.2 makes it faster", {(1, 2)}),
        ("A title", set()),
        ("The V8 engine over ipv4", set()),
        ("Raises $1.5 billion", set()),
        ("Raises $ 1.5", set()),
        ("Raises 1.5 billion", set()),
        ("Raises 1.5B", set()),
        ("Costs 5.10 € or 1,234.50", set()),
        ("Up 2.5%, or 2.5 percent", set()),
        ("A 2.4 GHz radio, 1.5x as fast, with a 6.1-inch screen", set()),
        ("On 10.12.2026", set()),
        ("On 12.24.2026", set()),
        ("At 10.0.0.1", set()),
        ("On 1.2.example.com/3.4", set()),
        ("Build " + "9" * 5000 + ".1", set()),
        ("", set()),
    ],
)
def test_the_versions_a_title_names(title: str, versions: set[tuple[int, ...]]) -> None:
    assert named(title) == versions


@given(st.text(st.sampled_from("0129.vVx-+ab$% "), max_size=200))
def test_any_title_has_an_answer(title: str) -> None:
    assert not told_apart(versions_named(UntrustedText(title)), versions_named(UntrustedText(title)))


@pytest.mark.parametrize(
    ("one", "other", "apart"),
    [
        ("Tool 1.2.304", "Tool 1.2.305", True),
        ("Tool v1.2.305", "Tool 1.2.305 is out", False),
        ("Tool 1.2", "Tool 1.2.305", False),
        ("Tool v5", "Tool 5.1", False),
        ("Tool 1.2", "Tool 1.20", True),
        ("Tool 1.2 and 1.3", "Tool 1.3", False),
        ("Tool", "Tool 1.2.305", False),
        ("Tool", "Tool", False),
    ],
)
def test_two_versions_are_told_apart(one: str, other: str, apart: bool) -> None:
    for this, that in ((one, other), (other, one)):
        assert told_apart(versions_named(UntrustedText(this)), versions_named(UntrustedText(that))) is apart
