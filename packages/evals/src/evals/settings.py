"""``evals-setup`` and ``evals-check`` settings, from the environment.

The Langfuse project is the one Story desk traces to: the SDK's own variable names, unprefixed, as ``TRACER=langfuse``
reads them. The rest is ``EVALS_``-prefixed."""

from typing import Final

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ENVIRONMENT: Final = "default"
"""Langfuse's environment for a trace that names none (``LANGFUSE_TRACING_ENVIRONMENT`` unset)."""


class LangfuseSettings(BaseSettings):
    """The project's address and keys: ``LANGFUSE_HOST``, ``LANGFUSE_PUBLIC_KEY``, ``LANGFUSE_SECRET_KEY``; and the
    environment its live traces carry, ``LANGFUSE_TRACING_ENVIRONMENT`` (the SDK's default when unset)."""

    model_config = SettingsConfigDict(env_prefix="LANGFUSE_", frozen=True)

    host: AnyHttpUrl
    public_key: str
    secret_key: SecretStr
    tracing_environment: str = DEFAULT_ENVIRONMENT


class EndpointSettings(BaseSettings):
    """An OpenAI-compatible gateway and the key models are called with there."""

    model_config = SettingsConfigDict(frozen=True)

    llm_base_url: AnyHttpUrl
    llm_api_key: SecretStr


class JudgeEndpointSettings(EndpointSettings):
    """The gateway the judges' model is called through, and its key: ``EVALS_LLM_BASE_URL`` and ``EVALS_LLM_API_KEY``.
    ``digest-eval`` calls a judge through it directly."""

    model_config = SettingsConfigDict(env_prefix="EVALS_", frozen=True)


class CandidateEndpointSettings(EndpointSettings):
    """The gateway ``story-eval``'s candidate models are called through, and their key:
    ``EVALS_CANDIDATES_LLM_BASE_URL`` and ``EVALS_CANDIDATES_LLM_API_KEY``. A key of its own, so that the candidates'
    calls and the judges' are capped apart: a gateway can price the two kinds of model differently."""

    model_config = SettingsConfigDict(env_prefix="EVALS_CANDIDATES_", frozen=True)


class SetupSettings(JudgeEndpointSettings):
    """What ``evals-setup`` writes beyond the rubric: the judges' model, the gateway they call it through and its key
    (stored in Langfuse's LLM connection, which never gives it back), and the share of live calls judged."""

    judge_model: str = Field(min_length=1)
    sampling: float = Field(default=0.2, gt=0, le=1)
