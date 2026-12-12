"""Every file sameness's consumers read, and the only module of the package that reads one: the package's own mechanics
prompts, default bundle and seed cases (package data), and an install's bundle directory. Not a pure module: the
import contracts keep ``domain``, ``ports`` and ``app`` of every service away from it, so only composition roots and
adapters read files.

Package data, under ``sameness/``: ``prompts/{place,describe,compare}.md``, ``default/`` (a bundle: ``guide.md``,
``examples.json`` holding ``[]``, ``bundle.json``), ``seed_cases/*.yaml`` (each a YAML list of ``SeedCase``)."""

from pathlib import Path
from typing import Final

from primitives.fingerprint import Fingerprint
from sameness.judge import Mechanics
from sameness.seeds import SeedCase
from sameness.version import VersionFingerprint

DEFAULT_VERSION: Final = VersionFingerprint(Fingerprint("sha256:" + "0" * 64))
"""The shipped default bundle's fingerprint, written here by hand: editing the default guide changes it, and a test
holds the two together (S2.1 sets the real value)."""


def mechanics() -> Mechanics:
    """The three prompts, each a ``PromptRef`` named ``place``, ``describe`` or ``compare`` whose ``version`` is the
    fingerprint of its text. Raises ``primitives.errors.UnusableFile`` when one is missing: the start stops."""
    raise NotImplementedError


def default_bundle() -> dict[str, bytes]:
    """The shipped default bundle's files by name (``sameness.bundle.BUNDLE_FILES``): a generic guide, no examples, no
    parent, no evidence. Read with ``read_bundle(default_bundle(), named=DEFAULT_VERSION)``."""
    raise NotImplementedError


def read_bundle_dir(path: Path) -> dict[str, bytes]:
    """The files of ``sameness.bundle.BUNDLE_FILES`` found directly in ``path``, by name; others are not read (a
    ConfigMap mount holds its own). A missing one is left out, for ``parse_bundle`` to refuse by name. Raises
    ``primitives.errors.UnusableFile`` naming ``path`` when it is not a readable directory."""
    raise NotImplementedError


def seed_cases() -> tuple[SeedCase, ...]:
    """Every shipped seed file's cases, file by file in name order. Raises ``primitives.errors.UnusableFile`` naming the
    file: not YAML, a case that does not fit ``SeedCase``, two cases with one id, or one link in two cases."""
    raise NotImplementedError
