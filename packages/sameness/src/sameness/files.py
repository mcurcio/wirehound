"""Every file sameness's consumers read, and the only module of the package that reads one: the package's own mechanics
prompts, default bundle and seed cases (package data), and an install's bundle directory. Not a pure module: the
import contracts keep ``domain``, ``ports`` and ``app`` of every service away from it, so only composition roots and
adapters read files.

Package data, under ``sameness/``: ``prompts/{place,describe,compare}.md``, ``default/`` (a bundle: ``guide.md``,
``examples.json`` holding ``[]``, ``bundle.json``), ``seed_cases/*.yaml`` (each a YAML list of ``SeedCase``)."""

from collections import Counter
from pathlib import Path
from typing import Final

import yaml
from pydantic import TypeAdapter, ValidationError

from models.port import PromptRef
from primitives.errors import UnusableFile
from primitives.fingerprint import Fingerprint, fingerprint_of
from sameness.bundle import BUNDLE_FILES
from sameness.judge import Mechanics
from sameness.seeds import SeedCase
from sameness.version import VersionFingerprint

DEFAULT_VERSION: Final = VersionFingerprint(
    Fingerprint("sha256:0efbfbfc001ad10e7d5f7c3b3fc35ac47ff22f6c97fa87897f6eb26ce5a0d742")
)
"""The shipped default bundle's fingerprint, written here by hand: editing the default guide changes it, and a test
holds the two together."""

_HERE: Final = Path(__file__).parent
_SEED_CASES: Final = TypeAdapter(tuple[SeedCase, ...])


def mechanics() -> Mechanics:
    """The three prompts, each a ``PromptRef`` named ``place``, ``describe`` or ``compare`` whose ``version`` is the
    fingerprint of its text. Raises ``primitives.errors.UnusableFile`` when one is missing: the start stops."""
    place, describe, compare = (_prompt(name) for name in ("place", "describe", "compare"))
    return Mechanics(place=place, describe=describe, compare=compare)


def _prompt(name: str) -> PromptRef:
    content = _read(_HERE / "prompts" / f"{name}.md")
    try:
        text = content.decode()
    except UnicodeDecodeError:
        raise UnusableFile(f"{_HERE / 'prompts' / name}.md: not UTF-8") from None
    return PromptRef(name=name, version=fingerprint_of(content), text=text)


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise UnusableFile(f"{path}: cannot be read: {error.strerror}") from None


def default_bundle() -> dict[str, bytes]:
    """The shipped default bundle's files by name (``sameness.bundle.BUNDLE_FILES``): a generic guide, no examples, no
    parent, no evidence. Read with ``read_bundle(default_bundle(), named=DEFAULT_VERSION)``."""
    return read_bundle_dir(_HERE / "default")


def read_bundle_dir(path: Path) -> dict[str, bytes]:
    """The files of ``sameness.bundle.BUNDLE_FILES`` found directly in ``path``, by name; others are not read (a
    ConfigMap mount holds its own). A missing one is left out, for ``parse_bundle`` to refuse by name. Raises
    ``primitives.errors.UnusableFile`` naming ``path`` when it is not a readable directory."""
    if not path.is_dir():
        raise UnusableFile(f"{path}: not a directory that can be read")
    return {name: _read(path / name) for name in BUNDLE_FILES if (path / name).is_file()}


def seed_cases() -> tuple[SeedCase, ...]:
    """Every shipped seed file's cases, file by file in name order. Raises ``primitives.errors.UnusableFile`` naming the
    file: not YAML, a case that does not fit ``SeedCase``, two cases with one id, or one link in two cases."""
    cases: list[SeedCase] = []
    ids: Counter[str] = Counter()
    links: Counter[str] = Counter()
    for file in sorted((_HERE / "seed_cases").glob("*.yaml")):
        found = _cases(file)
        ids.update(case.id for case in found)
        links.update(link for case in found for link in {case.first.link, case.second.link})
        if doubled := sorted(case for case, count in ids.items() if count > 1):
            raise UnusableFile(f"{file}: two cases have the id {doubled[0]}")
        if shared := sorted(link for link, count in links.items() if count > 1):
            raise UnusableFile(f"{file}: two cases have the link {shared[0]}")
        cases += found
    return tuple(cases)


def _cases(file: Path) -> tuple[SeedCase, ...]:
    try:
        held = yaml.safe_load(_read(file))
    except yaml.YAMLError:
        raise UnusableFile(f"{file}: not YAML") from None
    try:
        return _SEED_CASES.validate_python(held)
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        raise UnusableFile(f"{file}: {where or 'the file'}: {first['type']}") from None
