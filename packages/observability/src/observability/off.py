"""The tracer for installs without one (``TRACER=off``): every call is a no-op."""

from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext

from observability.port import Generation, Span, TraceValue


class OffTracer:
    """Satisfies ``observability.port.Tracer``; records nothing."""

    def span(
        self, name: str, *, traceparent: str | None = None, attributes: Mapping[str, TraceValue] | None = None
    ) -> AbstractContextManager[Span]:
        return nullcontext(_OffSpan())

    def generation(
        self,
        name: str,
        *,
        prompt: str,
        prompt_version: str,
        model: str,
        attributes: Mapping[str, TraceValue] | None = None,
    ) -> AbstractContextManager[Generation]:
        return nullcontext(_OffSpan())


class _OffSpan:
    def set(self, key: str, value: TraceValue) -> None:
        pass

    def outcome(self, kind: str) -> None:
        pass

    def usage(self, *, input_tokens: int, output_tokens: int) -> None:
        pass
