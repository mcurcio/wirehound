"""The tracer for installs without one (``TRACER=off``): every call is a no-op."""

from collections.abc import Mapping
from contextlib import AbstractContextManager

from observability.port import Generation, Span, TraceValue


class OffTracer:
    """Satisfies ``observability.port.Tracer``; records nothing."""

    def span(
        self, name: str, *, traceparent: str | None = None, attributes: Mapping[str, TraceValue] | None = None
    ) -> AbstractContextManager[Span]:
        raise NotImplementedError

    def generation(
        self,
        name: str,
        *,
        prompt: str,
        prompt_version: str,
        model: str,
        attributes: Mapping[str, TraceValue] | None = None,
    ) -> AbstractContextManager[Generation]:
        raise NotImplementedError
