"""The bundle: three plain files, read back to the version they were written from, or refused by kind."""

import json
from typing import TYPE_CHECKING

import pytest

from contracts.ids import Url
from primitives.fingerprint import fingerprint_of_parts
from primitives.result import Err, Ok
from sameness.bundle import (
    BUNDLE_FILES,
    EXAMPLES_FILE,
    GUIDE_FILE,
    MANIFEST_FILE,
    BundleRefusal,
    parse_bundle,
    read_bundle,
    write_bundle,
)
from sameness.version import Evidence, ExampleSet, Guide, JudgeVersion, VersionFingerprint

if TYPE_CHECKING:
    from packages.sameness.tests.conftest import Readings

PARENT = VersionFingerprint(fingerprint_of_parts("the version in force"))


def full(readings: "Readings") -> JudgeVersion:
    pairs = ExampleSet((readings.pair("p2", "C", "D", "different-news"), readings.pair("p1", "A", "B")))
    unproved = JudgeVersion(Guide("# Guide\n\nSame event, same news.\n"), pairs)
    proved = Evidence(
        computed_for=unproved.fingerprint, runs=(Url("https://runs.example.com/1"),), dataset="v3", counts={"agree": 2}
    )
    return JudgeVersion(unproved.guide, pairs, parent=PARENT, evidence=proved)


def test_a_bundle_reads_back_to_its_version(readings: "Readings") -> None:
    version = full(readings)
    files = write_bundle(version)
    assert set(files) == set(BUNDLE_FILES)
    assert parse_bundle(files) == Ok(version)
    assert write_bundle(version) == files, "canonical"
    assert parse_bundle(files | {"..data": b"\xff", "other.txt": b"ignored"}) == Ok(version)
    assert read_bundle(files, named=version.fingerprint) == Ok(version)
    manifest = json.loads(files[MANIFEST_FILE])
    assert set(manifest) == {"format", "parent", "evidence"}, "the fingerprint is never stored"
    assert (manifest["format"], manifest["parent"]) == (1, PARENT)
    assert files[EXAMPLES_FILE].endswith(b"]\n")


def test_a_bundle_of_another_name_is_refused_with_its_own(readings: "Readings") -> None:
    version = full(readings)
    match read_bundle(write_bundle(version), named=PARENT):
        case Err(error=BundleRefusal(kind="not-named", computed=computed)):
            assert computed == version.fingerprint
        case other:
            pytest.fail(f"read as {other}")


def _refused(files: dict[str, bytes]) -> BundleRefusal:
    match parse_bundle(files):
        case Err(error=refusal):
            return refusal
        case Ok():
            pytest.fail("parsed")


def test_each_malformed_bundle_is_refused_by_its_kind(readings: "Readings") -> None:
    version = full(readings)
    good = write_bundle(version)
    manifest = json.loads(good[MANIFEST_FILE])
    examples = json.loads(good[EXAMPLES_FILE])

    def with_manifest(**changes: object) -> dict[str, bytes]:
        return good | {MANIFEST_FILE: json.dumps(manifest | changes).encode()}

    nameless = [examples[0] | {"graded_by": " "}]
    cases: list[tuple[dict[str, bytes], str]] = [
        ({name: good[name] for name in (GUIDE_FILE, MANIFEST_FILE)}, "missing-file"),
        (good | {GUIDE_FILE: b"\xff\xfe"}, "not-utf8"),
        (good | {EXAMPLES_FILE: b"[{"}, "not-json"),
        (with_manifest(format=2), "unknown-format"),
        (good | {MANIFEST_FILE: b"[]"}, "unknown-format"),
        (good | {EXAMPLES_FILE: json.dumps(nameless).encode()}, "invalid"),
        (good | {EXAMPLES_FILE: json.dumps([examples[0], examples[0]]).encode()}, "invalid"),
        (with_manifest(parent="v7"), "invalid"),
        (with_manifest(extra=True), "invalid"),
        (with_manifest(evidence=manifest["evidence"] | {"computed_for": PARENT}), "evidence-for-another-version"),
    ]
    for files, kind in cases:
        refusal = _refused(files)
        assert refusal.kind == kind, (kind, refusal)
        assert "C" not in refusal.detail.split(), "no text from the files"
    assert _refused(cases[0][0]).detail == f"{EXAMPLES_FILE} missing"
    assert _refused(cases[-1][0]).computed == version.fingerprint
    assert "graded_by" in _refused(cases[5][0]).detail
