"""Content fingerprints: one content, one fingerprint, and parts that cannot run into each other."""

import re

from hypothesis import given
from hypothesis import strategies as st

from primitives.fingerprint import FINGERPRINT_PATTERN, fingerprint_of, fingerprint_of_parts, short_of


def test_a_fingerprint_is_sha256_of_the_bytes_exactly() -> None:
    assert fingerprint_of(b"") == "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert fingerprint_of(b"a\n") != fingerprint_of(b"a\r\n"), "line ends are not normalised"
    assert re.fullmatch(FINGERPRINT_PATTERN, fingerprint_of(b"anything"))


def test_parts_are_length_prefixed() -> None:
    assert fingerprint_of_parts("ab", "c") != fingerprint_of_parts("a", "bc")
    assert fingerprint_of_parts("a", "") != fingerprint_of_parts("a")
    assert fingerprint_of_parts("guide", "x") == fingerprint_of_parts("guide", "x"), "deterministic"
    assert re.fullmatch(FINGERPRINT_PATTERN, fingerprint_of_parts("a", "b"))


@given(st.lists(st.text()), st.lists(st.text()))
def test_two_lists_of_parts_share_a_fingerprint_only_when_equal(one: list[str], other: list[str]) -> None:
    assert (fingerprint_of_parts(*one) == fingerprint_of_parts(*other)) == (one == other)


def test_a_short_fingerprint_is_its_first_eight_hex_digits() -> None:
    assert short_of(fingerprint_of(b"")) == "e3b0c442"
