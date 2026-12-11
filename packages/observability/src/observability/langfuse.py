"""The Langfuse tracer (S2): model calls as generations, events as spans, in the install's Langfuse project."""

from collections.abc import Mapping
from contextlib import AbstractContextManager

from pydantic import SecretStr

from observability.port import Generation, Span, TraceValue


class LangfuseTracer:
    """Satisfies ``observability.port.Tracer`` over the Langfuse SDK; flushes on shutdown."""

    def __init__(self, *, host: str, public_key: str, secret_key: SecretStr) -> None:
        raise NotImplementedError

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

    def shutdown(self) -> None:
        """Flush pending spans."""
        raise NotImplementedError
