"""A judge version is named by its guide and its example set, and by nothing it merely carries."""

from typing import TYPE_CHECKING

import pytest

from contracts.ids import Url
from primitives.fingerprint import fingerprint_of_parts
from sameness.version import Evidence, ExampleSet, Guide, JudgeVersion, JudgeVersionRef, VersionFingerprint

if TYPE_CHECKING:
    from packages.sameness.tests.conftest import Readings


def evidence(version: VersionFingerprint) -> Evidence:
    return Evidence(computed_for=version, runs=(Url("https://runs.example.com/1"),), counts={"agree": 3})


def test_the_fingerprint_changes_with_the_guide_or_any_pair(readings: "Readings") -> None:
    pairs = ExampleSet((readings.pair("p1", "A", "B"), readings.pair("p2", "C", "D", "different-news")))
    version = JudgeVersion(Guide("Same event, same news."), pairs)
    assert version.fingerprint == fingerprint_of_parts(
        "guide", version.guide.fingerprint, "examples", pairs.fingerprint
    )
    assert JudgeVersion(Guide("Same event, same news!"), pairs).fingerprint != version.fingerprint
    regraded = ExampleSet((readings.pair("p1", "A", "B"), readings.pair("p2", "C", "D", "same-news")))
    assert JudgeVersion(Guide("Same event, same news."), regraded).fingerprint != version.fingerprint
    fewer = ExampleSet((readings.pair("p1", "A", "B"),))
    assert JudgeVersion(Guide("Same event, same news."), fewer).fingerprint != version.fingerprint
    assert version.ref == JudgeVersionRef(version.fingerprint, version.guide.fingerprint, pairs.fingerprint)


def test_neither_the_parent_nor_the_evidence_names_it(readings: "Readings") -> None:
    pairs = ExampleSet((readings.pair("p1", "A", "B"),))
    plain = JudgeVersion(Guide("g"), pairs)
    carried = JudgeVersion(Guide("g"), pairs, parent=VersionFingerprint(fingerprint_of_parts("old")))
    proved = JudgeVersion(Guide("g"), pairs, evidence=evidence(plain.fingerprint))
    assert plain.fingerprint == carried.fingerprint == proved.fingerprint


def test_evidence_for_another_version_is_refused() -> None:
    other = VersionFingerprint(fingerprint_of_parts("another version"))
    with pytest.raises(ValueError, match="computed for"):
        JudgeVersion(Guide("g"), ExampleSet(()), evidence=evidence(other))


def test_an_example_set_keeps_pair_order_and_refuses_one_id_twice(readings: "Readings") -> None:
    one, two = readings.pair("p1", "A", "B"), readings.pair("p2", "C", "D")
    assert ExampleSet((two, one)) == ExampleSet((one, two))
    assert ExampleSet((two, one)).pairs == (one, two)
    with pytest.raises(ValueError, match="p1"):
        ExampleSet((one, two, readings.pair("p1", "E", "F")))
    assert ExampleSet(()).fingerprint == "none"
    assert Guide("g").fingerprint != Guide("g ").fingerprint
