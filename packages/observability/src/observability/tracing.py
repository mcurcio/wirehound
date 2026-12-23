"""Tracing: one decision per install (``TRACER``), Langfuse or ``off``.

With ``TRACER=langfuse`` every model call goes to the install's Langfuse project whole: the instructions, the data (the
sources' texts), the reply, the prompt's name and version and the ids the call is about. Kept whole so that online
evaluations can grade what the judge saw and said (the README says so). The variables are the Langfuse SDK's own
names and carry no service prefix: every service of an install traces to one project."""

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal, Self, final

from pydantic import AnyHttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


@final
@dataclass(frozen=True, slots=True)
class LangfuseProject:
    """The install's Langfuse project (moved from PR 2's ``models.openai_compatible.LangfuseTracing``)."""

    host: str
    public_key: str
    secret_key: SecretStr


class TracingSettings(BaseSettings):
    """``TRACER`` (``off`` | ``langfuse``), and with ``langfuse`` all three of ``LANGFUSE_HOST``,
    ``LANGFUSE_PUBLIC_KEY`` and ``LANGFUSE_SECRET_KEY`` (a missing one is refused by name at start)."""

    model_config = SettingsConfigDict(frozen=True, env_ignore_empty=True)

    tracer: Literal["off", "langfuse"] = "off"
    langfuse_host: AnyHttpUrl | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    @model_validator(mode="after")
    def _langfuse_has_all_it_needs(self) -> Self:
        """``ValueError`` naming each missing variable (``TRACER=langfuse needs LANGFUSE_HOST, ...``)."""
        if self.tracer == "langfuse":
            wanted = ("langfuse_host", "langfuse_public_key", "langfuse_secret_key")
            if missing := [name.upper() for name in wanted if getattr(self, name) is None]:
                raise ValueError(f"TRACER=langfuse needs {', '.join(missing)}")
        return self

    def project(self) -> LangfuseProject | None:
        """``None`` with ``TRACER=off``: the one place that decides, so no caller tells the modes apart."""
        if self.tracer == "off" or not (self.langfuse_host and self.langfuse_public_key and self.langfuse_secret_key):
            return None
        return LangfuseProject(
            host=str(self.langfuse_host).rstrip("/"),
            public_key=self.langfuse_public_key,
            secret_key=self.langfuse_secret_key,
        )


def trace_openai(project: LangfuseProject, *, environment: str | None = None) -> Callable[[], None]:
    """Have Langfuse's drop-in trace every OpenAI client call of this process; answers what sends the rest of the
    traces (call it at shutdown, or the last ones are lost). Moved from PR 2's ``models.openai_compatible._trace_to``.
    ``environment``: the client's, in place of ``LANGFUSE_TRACING_ENVIRONMENT``.

    Imported here and not above: the import alone replaces the OpenAI client's methods, also where tracing is off."""
    import langfuse.openai  # noqa: F401
    from langfuse import Langfuse

    logging.getLogger("langfuse").addFilter(_holds_no_reply)
    return Langfuse(
        base_url=project.host,
        public_key=project.public_key,
        secret_key=project.secret_key.get_secret_value(),
        environment=environment,
    ).shutdown


def trace_attributes(*, session_id: str | None, tags: Sequence[str]) -> AbstractContextManager[object]:
    """The session and tags of the traces of the calls made inside it (Langfuse's ``propagate_attributes``: the
    drop-in passes a ``session_id`` or ``tags`` argument on to the endpoint, which refuses it). Only with tracing on:
    the import replaces the OpenAI client's methods, like ``trace_openai``'s."""
    from langfuse import propagate_attributes

    return propagate_attributes(session_id=session_id, tags=list(tags))


def _holds_no_reply(record: logging.LogRecord) -> bool:
    """The drop-in logs a failed call as the exception itself, with what the endpoint said; the models adapter logs it
    without."""
    return not isinstance(record.msg, Exception)


_LOG = logging.getLogger(__name__)


def trace_score(project: LangfuseProject, *, trace_id: str, name: str, kept: bool, comment: str | None) -> None:
    """A boolean score ``name`` on trace ``trace_id`` (32 lowercase hex digits), in the client ``trace_openai`` made for
    ``project``; its id is ``<name>-<trace_id>``, so a repeated note replaces the first. Queued and sent with the
    traces; never raises (a lost score is logged, the call it grades goes on)."""
    from langfuse import get_client

    try:
        get_client(public_key=project.public_key).create_score(
            name=name,
            value=1.0 if kept else 0.0,
            data_type="BOOLEAN",
            trace_id=trace_id,
            score_id=f"{name}-{trace_id}",
            comment=comment,
        )
    except Exception:  # a grade must never fail the work it grades
        _LOG.warning("score %s not recorded", name, exc_info=True)
