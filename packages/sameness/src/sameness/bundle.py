"""The version bundle: the plain files of one judge version, and the one contract between training and the running
judge (module page, "The handoff"; Published Language). Propose (M4) writes it with :func:`write_bundle`; Story desk
reads it with :func:`read_bundle`. Bytes in, bytes out: reading and writing files is ``sameness.files``' job.

A bundle is three files in one directory; any other file there is ignored (a Kubernetes ConfigMap mount adds its own):

- ``guide.md``: the guide text, UTF-8.
- ``examples.json``: a JSON array of :class:`sameness.readings.GradedPair`, in ``pair_id`` order; ``[]`` for none.
- ``bundle.json``: ``{"format": 1, "parent": <version fingerprint> | null, "evidence": <Evidence> | null}``.

The version's fingerprint is not written in the bundle: the install names it, and the content must match the name."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, final

from primitives.result import Result
from sameness.version import JudgeVersion, VersionFingerprint

BUNDLE_FORMAT: Final = 1
GUIDE_FILE: Final = "guide.md"
EXAMPLES_FILE: Final = "examples.json"
MANIFEST_FILE: Final = "bundle.json"
BUNDLE_FILES: Final = (GUIDE_FILE, EXAMPLES_FILE, MANIFEST_FILE)

type BundleRefusalKind = Literal[
    "missing-file",  # one of BUNDLE_FILES is not given
    "not-utf8",  # a file is not UTF-8
    "not-json",  # examples.json or bundle.json is not JSON
    "unknown-format",  # bundle.json's format is not BUNDLE_FORMAT
    "invalid",  # a value does not fit its shape: an example that names no grader, two pairs with one id, ...
    "evidence-for-another-version",  # evidence.computed_for is not the content's fingerprint
    "not-named",  # the content's fingerprint is not the one the install names
]


@final
@dataclass(frozen=True, slots=True)
class BundleRefusal:
    """Why a bundle cannot be used. ``detail`` names the file and the field path, never a text from the files (an
    example's texts are outside text)."""

    kind: BundleRefusalKind
    detail: str
    computed: VersionFingerprint | None = None
    """For ``not-named`` and ``evidence-for-another-version``: the content's own fingerprint, so the operator can
    name it."""


def parse_bundle(files: Mapping[str, bytes]) -> Result[JudgeVersion, BundleRefusal]:
    """The judge version the files hold, by file name. Every refusal but ``not-named``."""
    raise NotImplementedError


def read_bundle(files: Mapping[str, bytes], *, named: VersionFingerprint) -> Result[JudgeVersion, BundleRefusal]:
    """:func:`parse_bundle`, then ``not-named`` when its fingerprint is not ``named``: a file changed in place without
    a new name stops the start instead of switching versions silently."""
    raise NotImplementedError


def write_bundle(version: JudgeVersion) -> dict[str, bytes]:
    """The three files of ``version``, canonical (sorted keys, two-space indent, a final line end), so that
    ``write_bundle(parse_bundle(write_bundle(v)))`` is byte for byte ``write_bundle(v)``."""
    raise NotImplementedError
