"""The source list: one YAML file, ``sources:`` a list of ``SourceConfig`` mappings (``examples/sources.yaml``)."""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from contracts.ids import SourceId
from sourcing.domain.sources import SourceConfig


class SourceListError(Exception):
    """A bad source list: names the file, the line and the entry's problem. Raised at start; the start stops."""


class FileSourceList:
    """Satisfies ``sourcing.ports.SourceList``; read once at start."""

    def __init__(self, sources: Sequence[SourceConfig]) -> None:
        """Refuses duplicate ids."""
        raise NotImplementedError

    def due(self, slot: datetime) -> Sequence[SourceConfig]:
        raise NotImplementedError

    def get(self, source_id: SourceId) -> SourceConfig | None:
        raise NotImplementedError


def load_source_list(path: Path) -> FileSourceList:
    """Parse and check every entry; raises :class:`SourceListError` with the first bad entry's line."""
    raise NotImplementedError
