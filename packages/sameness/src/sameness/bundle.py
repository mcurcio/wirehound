"""The version bundle: the plain files of one judge version, and the one contract between training and the running
judge (module page, "The handoff"; Published Language). Propose (M4) writes it with :func:`write_bundle`; Story desk
reads it with :func:`read_bundle`. Bytes in, bytes out: reading and writing files is ``sameness.files``' job.

A bundle is three files in one directory; any other file there is ignored (a Kubernetes ConfigMap mount adds its own):

- ``guide.md``: the guide text, UTF-8.
- ``examples.json``: a JSON array of :class:`sameness.readings.GradedPair`, in ``pair_id`` order; ``[]`` for none.
- ``bundle.json``: ``{"format": 1, "parent": <version fingerprint> | null, "evidence": <Evidence> | null}``.

The version's fingerprint is not written in the bundle: the install names it, and the content must match the name."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal, final

from pydantic import TypeAdapter, ValidationError

from primitives.fingerprint import FINGERPRINT_PATTERN, Fingerprint
from primitives.result import Err, Ok, Result
from sameness.readings import GradedPair, canonical_json
from sameness.version import Evidence, ExampleSet, Guide, JudgeVersion, VersionFingerprint, as_json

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


_PAIRS: Final = TypeAdapter(tuple[GradedPair, ...])
_MANIFEST_KEYS: Final = frozenset({"format", "parent", "evidence"})


class _Refused(Exception):
    def __init__(self, refusal: BundleRefusal) -> None:
        self.refusal = refusal


def parse_bundle(files: Mapping[str, bytes]) -> Result[JudgeVersion, BundleRefusal]:
    """The judge version the files hold, by file name. Every refusal but ``not-named``."""
    try:
        return Ok(_parsed(files))
    except _Refused as refused:
        return Err(refused.refusal)


def read_bundle(files: Mapping[str, bytes], *, named: VersionFingerprint) -> Result[JudgeVersion, BundleRefusal]:
    """:func:`parse_bundle`, then ``not-named`` when its fingerprint is not ``named``: a file changed in place without
    a new name stops the start instead of switching versions silently."""
    parsed = parse_bundle(files)
    match parsed:
        case Ok(value=version) if version.fingerprint != named:
            return Err(BundleRefusal("not-named", f"the bundle is not {named}", computed=version.fingerprint))
        case _:
            return parsed


def write_bundle(version: JudgeVersion) -> dict[str, bytes]:
    """The three files of ``version``, canonical (sorted keys, two-space indent, a final line end), so that
    ``write_bundle(parse_bundle(write_bundle(v)))`` is byte for byte ``write_bundle(v)``."""
    evidence = None if version.evidence is None else version.evidence.model_dump(mode="json")
    return {
        GUIDE_FILE: version.guide.text.encode(),
        EXAMPLES_FILE: canonical_json(as_json(version.examples.pairs)),
        MANIFEST_FILE: canonical_json({"format": BUNDLE_FORMAT, "parent": version.parent, "evidence": evidence}),
    }


def _parsed(files: Mapping[str, bytes]) -> JudgeVersion:
    if missing := [name for name in BUNDLE_FILES if name not in files]:
        raise _Refused(BundleRefusal("missing-file", f"{', '.join(missing)} missing"))
    guide, examples, manifest = (_text(name, files[name]) for name in BUNDLE_FILES)
    held = _json(MANIFEST_FILE, manifest)
    if not isinstance(held, dict) or held.get("format") != BUNDLE_FORMAT:
        found = held.get("format") if isinstance(held, dict) else None
        raise _Refused(BundleRefusal("unknown-format", f"{MANIFEST_FILE}: format is not {BUNDLE_FORMAT}: {found!r}"))
    if others := sorted(set(held) - _MANIFEST_KEYS):
        raise _Refused(BundleRefusal("invalid", f"{MANIFEST_FILE}: unknown field {', '.join(others)}"))
    parent = held.get("parent")
    if parent is not None and not (isinstance(parent, str) and re.fullmatch(FINGERPRINT_PATTERN, parent)):
        raise _Refused(BundleRefusal("invalid", f"{MANIFEST_FILE}: parent is not a fingerprint"))
    evidence = _valid(MANIFEST_FILE, "evidence", lambda: _evidence(held.get("evidence")))
    pairs = _valid(EXAMPLES_FILE, "", lambda: _PAIRS.validate_python(_json(EXAMPLES_FILE, examples)))
    example_set = _valid(EXAMPLES_FILE, "", lambda: ExampleSet(pairs))
    named = None if parent is None else VersionFingerprint(Fingerprint(parent))
    unproved = JudgeVersion(guide=Guide(guide), examples=example_set, parent=named)
    if evidence is not None and evidence.computed_for != unproved.fingerprint:
        raise _Refused(
            BundleRefusal(
                "evidence-for-another-version",
                f"{MANIFEST_FILE}: evidence.computed_for is {evidence.computed_for}",
                computed=unproved.fingerprint,
            )
        )
    return JudgeVersion(guide=unproved.guide, examples=example_set, parent=named, evidence=evidence)


def _text(name: str, content: bytes) -> str:
    try:
        return content.decode()
    except UnicodeDecodeError as error:
        raise _Refused(BundleRefusal("not-utf8", f"{name}: not UTF-8 at byte {error.start}")) from None


def _json(name: str, text: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise _Refused(BundleRefusal("not-json", f"{name}: not JSON at line {error.lineno}")) from None


def _evidence(held: object) -> Evidence | None:
    return None if held is None else Evidence.model_validate(held)


def _valid[T](name: str, field: str, build: Callable[[], T]) -> T:
    """``build()``; a value that does not fit is ``invalid``, named by file and field path (never by its text)."""
    try:
        return build()
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False)[0]
        where = ".".join(str(part) for part in (field, *first["loc"]) if part != "")
        raise _Refused(BundleRefusal("invalid", f"{name}: {where or 'the value'}: {first['type']}")) from None
    except ValueError as error:
        raise _Refused(BundleRefusal("invalid", f"{name}: {error}")) from None
