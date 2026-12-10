"""The Tracer port: spans for events and model calls, carrying ids, kinds, counts and checked lines only."""

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Protocol

type TraceValue = str | int | float | bool
"""What a span may carry. ``UntrustedText`` is not a member and not a ``str`` subtype, so it is refused by type."""


class Span(Protocol):
    def set(self, key: str, value: TraceValue) -> None:
        """Attach one attribute."""
        ...

    def outcome(self, kind: str) -> None:
        """The span's result kind (``"handled"``, ``"parked"``, ``"unavailable"``, a ``ModelError``)."""
        ...


class Generation(Span, Protocol):
    def usage(self, *, input_tokens: int, output_tokens: int) -> None:
        """Token counts of one model call."""
        ...


class Tracer(Protocol):
    def span(
        self, name: str, *, traceparent: str | None = None, attributes: Mapping[str, TraceValue] | None = None
    ) -> AbstractContextManager[Span]:
        """A span, continuing the W3C trace ``traceparent`` when given (the hop passes it per event)."""
        ...

    def generation(
        self,
        name: str,
        *,
        prompt: str,
        prompt_version: str,
        model: str,
        attributes: Mapping[str, TraceValue] | None = None,
    ) -> AbstractContextManager[Generation]:
        """A model call: which prompt file and version, which model; never the prompt's data or the answer's text."""
        ...
