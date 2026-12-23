"""The model eval's files: the shipped trap cases (package data, ``eval_cases/*.yaml``, each a YAML list of
``app.eval_cases.EvalCase``) and the results file (JSON, ``app.model_eval.Results``)."""

import os
from pathlib import Path
from typing import Final

import yaml
from pydantic import TypeAdapter, ValidationError

from digest_desk.app.eval_cases import EvalCase
from digest_desk.app.model_eval import Results
from primitives.errors import UnusableFile

_CASES: Final = Path(__file__).parents[1] / "eval_cases"
_TRAPS: Final = TypeAdapter(tuple[EvalCase, ...])


def trap_cases() -> tuple[EvalCase, ...]:
    """Every shipped trap case, file by file in name order. Raises ``primitives.errors.UnusableFile`` naming the file:
    not YAML, a case that does not fit, a case marked traced, or two cases with one id."""
    cases: list[EvalCase] = []
    for file in sorted(_CASES.glob("*.yaml")):
        try:
            found = _TRAPS.validate_python(yaml.safe_load(file.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as error:
            raise UnusableFile(f"{file}: cannot be read: {error}") from None
        except yaml.YAMLError:
            raise UnusableFile(f"{file}: not YAML") from None
        except ValidationError as error:
            raise UnusableFile(f"{file}: {_first(error)}") from None
        if any(case.traced for case in found):
            raise UnusableFile(f"{file}: a shipped case is not traced")
        cases += found
        if len({case.id for case in cases}) < len(cases):
            raise UnusableFile(f"{file}: two cases have one id")
    return tuple(cases)


class JsonResults:
    """``app.model_eval.ResultsFile`` on one JSON file, written whole to a file beside it, then moved over it, so a
    run stopped mid-write leaves the last whole file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Results | None:
        """What the file holds, or ``None`` when there is no file. Raises ``primitives.errors.UnusableFile`` when it
        cannot be read or is not a results file of this version."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as error:
            raise UnusableFile(f"{self._path}: cannot be read: {error}") from None
        try:
            return Results.model_validate_json(text)
        except ValidationError as error:
            raise UnusableFile(f"{self._path}: not a digest-eval results file: {_first(error)}") from None

    def save(self, results: Results) -> None:
        written = self._path.with_name(f".{self._path.name}.writing")
        written.write_text(results.model_dump_json(indent=1), encoding="utf-8")
        os.replace(written, self._path)


def _first(error: ValidationError) -> str:
    first = error.errors(include_input=False, include_url=False)[0]
    return f"{'.'.join(str(part) for part in first['loc']) or 'the file'}: {first['type']}"
