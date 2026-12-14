"""What the package ships: the mechanics prompts, the default bundle under its written name, and the seed cases."""

from pathlib import Path

import pytest

from primitives.errors import UnusableFile
from primitives.fingerprint import fingerprint_of
from primitives.result import Ok
from sameness import files
from sameness.bundle import BUNDLE_FILES, read_bundle
from sameness.version import ExampleSet


def test_the_default_bundle_is_the_version_its_name_says() -> None:
    match read_bundle(files.default_bundle(), named=files.DEFAULT_VERSION):
        case Ok(value=version):
            assert version.examples == ExampleSet(())
            assert (version.parent, version.evidence) == (None, None)
        case refused:
            pytest.fail(f"{refused}: set DEFAULT_VERSION to the computed fingerprint")


def test_each_mechanics_prompt_is_named_by_its_text() -> None:
    mechanics = files.mechanics()
    for prompt in (mechanics.place, mechanics.describe, mechanics.compare):
        assert prompt.version == fingerprint_of(prompt.text.encode())
        assert prompt.text.rstrip().endswith("The guide:")
    assert [mechanics.place.name, mechanics.describe.name, mechanics.compare.name] == ["place", "describe", "compare"]


def test_the_seed_cases_load_each_id_and_link_once() -> None:
    cases = files.seed_cases()
    assert len({case.id for case in cases}) == len(cases) >= 9
    assert {case.label for case in cases} == {"same", "follows", "new"}
    assert any(case.aliases for case in cases)
    assert any(case.first.link == case.second.link for case in cases), "an address's next revision"


def test_a_bundle_directory_gives_only_the_bundle_files(tmp_path: Path) -> None:
    (tmp_path / "guide.md").write_text("g")
    (tmp_path / "..data").mkdir()
    (tmp_path / "notes.txt").write_text("not read")
    assert files.read_bundle_dir(tmp_path) == {"guide.md": b"g"}
    assert set(files.read_bundle_dir(Path(files.__file__).parent / "default")) == set(BUNDLE_FILES)
    with pytest.raises(UnusableFile, match=str(tmp_path / "none")):
        files.read_bundle_dir(tmp_path / "none")
