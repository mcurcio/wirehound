"""Tracing's one decision per install: ``TRACER`` and the three Langfuse variables, named without a service prefix."""

import pytest
from pydantic import SecretStr, ValidationError

from observability.tracing import LangfuseProject, TracingSettings

LANGFUSE = {
    "LANGFUSE_HOST": "https://langfuse.example.com/",
    "LANGFUSE_PUBLIC_KEY": "pk-lf-1",
    "LANGFUSE_SECRET_KEY": "sk-lf-1",
}


def test_off_traces_nothing_whatever_else_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in LANGFUSE.items():
        monkeypatch.setenv(name, value)
    assert TracingSettings().project() is None
    monkeypatch.setenv("TRACER", "off")
    assert TracingSettings().project() is None


def test_langfuse_names_its_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACER", "langfuse")
    for name, value in LANGFUSE.items():
        monkeypatch.setenv(name, value)
    assert TracingSettings().project() == LangfuseProject(
        host="https://langfuse.example.com", public_key="pk-lf-1", secret_key=SecretStr("sk-lf-1")
    )


def test_langfuse_names_each_variable_it_lacks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACER", "langfuse")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-1")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")  # empty counts as not set
    with pytest.raises(ValidationError) as raised:
        TracingSettings()
    (error,) = raised.value.errors(include_input=False)
    assert error["msg"] == "Value error, TRACER=langfuse needs LANGFUSE_HOST, LANGFUSE_SECRET_KEY"


def test_another_tracer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACER", "zipkin")
    with pytest.raises(ValidationError, match="tracer"):
        TracingSettings()
