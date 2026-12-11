"""The source list: one YAML file, ``sources:`` a list of ``SourceConfig`` mappings (``examples/sources.yaml``)."""

from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path

import yaml
from pydantic import ValidationError

from contracts.ids import SourceId
from primitives.errors import UnusableFile
from sourcing.domain.sources import SourceConfig, is_due


class SourceListError(UnusableFile):
    """A bad source list: names the file, the line and the entry's problem. Raised at start; the start stops."""


class FileSourceList:
    """Satisfies ``sourcing.ports.SourceList``; read once at start."""

    def __init__(self, sources: Sequence[SourceConfig]) -> None:
        """Refuses duplicate ids."""
        self._sources = {source.id: source for source in sources}
        if len(self._sources) != len(sources):
            raise SourceListError("two sources have the same id")

    def due(self, slot: datetime) -> Sequence[SourceConfig]:
        return [source for source in self._sources.values() if is_due(source, slot)]

    def get(self, source_id: SourceId) -> SourceConfig | None:
        return self._sources.get(source_id)


def load_source_list(path: Path) -> FileSourceList:
    """Parse and check every entry; raises :class:`SourceListError` with the first bad entry's line."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SourceListError(f"{path}: cannot be read: {error}") from error
    sources: dict[SourceId, SourceConfig] = {}
    try:
        for line, source in _entries(text):
            if source.id in sources:
                raise _BadEntry(line, f"another source already has the id {source.id!r}")
            sources[source.id] = source
    except _BadEntry as error:
        raise SourceListError(f"{path}:{error.line}: {error.problem}") from error
    return FileSourceList(tuple(sources.values()))


class _BadEntry(Exception):
    def __init__(self, line: int, problem: str) -> None:
        super().__init__(problem)
        self.line = line
        self.problem = problem


def _entries(text: str) -> Iterator[tuple[int, SourceConfig]]:
    """Each entry, checked, with the line it starts on (from 1)."""
    try:
        loader = yaml.SafeLoader(text)
    except yaml.reader.ReaderError as error:
        raise _BadEntry(text.count("\n", 0, error.position) + 1, f"not YAML: {error.reason}") from error
    try:
        root = loader.get_single_node()
    except Exception as error:
        raise _not_yaml(error, loader.line + 1) from error
    for node in _entry_nodes(root):
        line = _line(node)
        try:
            given = loader.construct_object(node, deep=True)
        except Exception as error:
            raise _not_yaml(error, line) from error
        try:
            # Strict: a quoted number or a ``yes`` is a typo here, not a number.
            source = SourceConfig.model_validate(given, strict=True)
        except ValidationError as error:
            raise _BadEntry(line, _summary(error)) from error
        if (unread := _not_read_yet(source)) is not None:
            raise _BadEntry(line, unread)
        yield line, source


def _not_yaml(error: Exception, line: int) -> _BadEntry:
    """``error``: whatever PyYAML raised. For a value that is not what it is written as (a date, a character's number)
    that can be any exception, of Python's own too, and its words can hold the value. ``line``: where none is given."""
    if isinstance(error, yaml.MarkedYAMLError) and (mark := error.problem_mark or error.context_mark) is not None:
        line = mark.line + 1
    if isinstance(error, yaml.scanner.ScannerError | yaml.parser.ParserError):  # these speak of signs alone
        return _BadEntry(line, f"not YAML: {error.problem}")
    return _BadEntry(line, "not YAML: a value is not what it is written as")


def _not_read_yet(source: SourceConfig) -> str | None:
    """What of a well-formed entry this version's Fetcher has no reader for. S3 brings both and deletes this."""
    if source.kind == "feed":
        return "kind: `feed` is not supported in this version, only `listing`"
    if source.link != "repo":
        return f"link: `{source.link}` is not supported in this version, only `repo`"
    return None


def _entry_nodes(root: yaml.Node | None) -> Sequence[yaml.Node]:
    """The items of the file's one key, ``sources``."""
    if not isinstance(root, yaml.MappingNode) or not root.value:
        raise _BadEntry(_line(root), "expected one key, `sources:`, holding a list")
    for key, _ in root.value:
        if key.value != "sources":
            raise _BadEntry(_line(key), f"unknown key {key.value!r}: expected only `sources:`")
    if len(root.value) > 1:
        raise _BadEntry(_line(root.value[1][0]), "`sources:` is given twice")
    held = root.value[0][1]
    if not isinstance(held, yaml.SequenceNode):
        raise _BadEntry(_line(held), "`sources:` is not a list")
    nodes: list[yaml.Node] = held.value
    return nodes


def _line(node: yaml.Node | None) -> int:
    return 1 if node is None else node.start_mark.line + 1


def _summary(error: ValidationError) -> str:
    """Every problem of one entry: the field and what is wrong, never the refused value (a feed URL can be private)."""
    return "; ".join(
        f"{'.'.join(map(str, each['loc'])) or 'entry'}: {each['msg']}"
        for each in error.errors(include_url=False, include_context=False, include_input=False)
    )
