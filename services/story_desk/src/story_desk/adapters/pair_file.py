"""The labelled pairs that ``evaluate-placement`` measures the judgement with, from a YAML file."""

from pathlib import Path
from typing import Final

import yaml
from pydantic import TypeAdapter, ValidationError

from primitives.errors import UnusableFile
from story_desk.app.evaluation import Pair


class PairFileError(UnusableFile):
    """The file of pairs cannot be used."""


_PAIRS: Final = TypeAdapter(tuple[Pair, ...])


def load_pairs(path: Path) -> tuple[Pair, ...]:
    """The YAML list at ``path``; raises :class:`PairFileError`."""
    try:
        listed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise PairFileError(f"{path}: cannot be read: {error.strerror}") from None
    except UnicodeDecodeError:
        raise PairFileError(f"{path}: not UTF-8") from None
    except Exception as error:  # PyYAML's own, or whatever Python raised at a value that is not what it is written as
        mark = getattr(error, "problem_mark", None)
        raise PairFileError(f"{path}: not YAML{f', line {mark.line + 1}' if mark else ''}") from None
    try:
        pairs = _PAIRS.validate_python(listed)
    except ValidationError as error:
        problems = error.errors(include_url=False, include_context=False, include_input=False)
        shown = "; ".join(f"{'.'.join(map(str, each['loc'])) or 'file'}: {each['msg']}" for each in problems[:5])
        raise PairFileError(f"{path}: {shown}") from None
    if not pairs:
        raise PairFileError(f"{path}: no pairs")
    if len({pair.id for pair in pairs}) != len(pairs):
        raise PairFileError(f"{path}: two pairs have one id")
    links = [item.link for pair in pairs for item in (pair.first, pair.second)]
    if len(set(links)) != len(links):
        raise PairFileError(f"{path}: two items have one link")
    return pairs
