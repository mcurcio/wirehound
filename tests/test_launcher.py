"""The command line, as an operator runs it."""

import re
import runpy
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

import launcher
from persistence.testing.postgres import fresh_database

ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples"
MODEL_SETTINGS = {
    "STORY_DESK_MODEL_BASE_URL": "http://127.0.0.1:9/v1",  # nobody is there
    "STORY_DESK_MODEL_API_KEY": "a key",
    "STORY_DESK_JUDGE_MODEL": "judge-1",
    "STORY_DESK_EMBED_MODEL": "embed-1",
}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What ``serve`` handed to uvicorn, which does not run."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **options: calls.append({"app": app, **options}))
    return calls


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The environment of every service."""
    consumers = tmp_path / "consumers.yaml"
    consumers.write_text(f"- {{name: reader, scope: feed, password_sha256: '{'0' * 64}'}}\n", encoding="utf-8")
    for service in ("SOURCING", "STORY_DESK", "CONSUMER_API"):
        monkeypatch.setenv(f"{service}_DATABASE_URL", "postgresql+psycopg://nobody@localhost:1/none")
        monkeypatch.setenv(f"{service}_HOP_TOKEN", "a token")
    monkeypatch.setenv("SOURCING_FETCHER_URL", "http://fetcher.example")
    monkeypatch.setenv("SOURCING_SOURCE_LIST", str(EXAMPLES / "sources.yaml"))
    monkeypatch.setenv("FETCHER_USER_AGENT", "a test")
    for setting, value in MODEL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    monkeypatch.setenv("CONSUMER_API_CONSUMERS_FILE", str(consumers))
    monkeypatch.setenv("CONSUMER_API_FEED_ID", "urn:example:news")
    monkeypatch.setenv("CONSUMER_API_PUBLIC_URL", "http://news.example")


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize("service", ["sourcing", "fetcher", "story-desk", "consumer-api"])
def test_serve_runs_the_named_service(service: str, served: list[dict[str, Any]]) -> None:
    assert launcher.main(["serve", service, "--host", "192.0.2.1", "--port", "81"]) == 0

    (call,) = served
    assert (call["host"], call["port"]) == ("192.0.2.1", 81)
    assert call["app"].title.lower().replace(" ", "-") == service
    assert TestClient(call["app"]).get("/healthz").status_code == 200


def test_unusable_settings_are_named_and_never_shown(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], served: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("SOURCING_DATABASE_URL", "postgresql+psycopg://sourcing:hunter2@db/sourcing")
    monkeypatch.setenv("SOURCING_FETCHER_URL", "hunter3")

    assert launcher.main(["serve", "sourcing"]) == 1

    assert served == []
    said = "".join(capsys.readouterr())
    for name in ("SOURCING_HOP_TOKEN", "SOURCING_FETCHER_URL", "SOURCING_SOURCE_LIST"):
        assert f"{name}: " in said
    assert "SOURCING_DATABASE_URL" not in said
    assert "hunter" not in said


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api"])
def test_an_empty_hop_token_is_named(
    service: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], served: list[dict[str, Any]]
) -> None:
    setting = f"{service.replace('-', '_').upper()}_HOP_TOKEN"
    monkeypatch.setenv(setting, " ")
    assert launcher.main(["serve", service]) == 1
    assert served == []
    assert capsys.readouterr().err == f"{service} cannot start:\n  {setting}: Value error, the hop token is empty\n"


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize(
    ("service", "setting", "text", "problem"),
    [
        ("sourcing", "SOURCING_SOURCE_LIST", "sources:\n  - id: a\n", "{file}:2: "),
        ("sourcing", "SOURCING_SOURCE_LIST", None, "{file}: cannot be read: "),
        ("consumer-api", "CONSUMER_API_CONSUMERS_FILE", "- {name: a, password: hunter2}\n", "{file}: 0.scope: "),
        ("consumer-api", "CONSUMER_API_CONSUMERS_FILE", None, "{file}: cannot be read: "),
        ("sourcing", "SOURCING_SOURCE_LIST", "sources:\n  - id: 2026-99-99\n", "{file}:2: "),
        ("consumer-api", "CONSUMER_API_CONSUMERS_FILE", "- {name: 2026-99-99, password: hunter2}\n", "{file}: "),
        (
            "consumer-api",
            "CONSUMER_API_CONSUMERS_FILE",
            f"- {{name: a, scope: feed, password_sha256: '{'0' * 64}'}}\n" * 2,
            "two consumers have one name",
        ),
    ],
    ids=[
        "bad-sources",
        "no-sources",
        "bad-consumers",
        "no-consumers",
        "sources-no-date",
        "consumers-no-date",
        "one-name-twice",
    ],
)
def test_an_unusable_file_is_told_in_one_line(
    service: str,
    setting: str,
    text: str | None,
    problem: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
) -> None:
    file = tmp_path / "given.yaml"
    if text is not None:
        file.write_text(text, encoding="utf-8")
    monkeypatch.setenv(setting, str(file))

    assert launcher.main(["serve", service]) == 1

    assert served == []
    said = capsys.readouterr().err
    assert said.startswith(f"{service} cannot start: {problem.format(file=file)}")
    assert said.count("\n") == 1
    assert "hunter" not in said


@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api"])
def test_migrate_makes_the_tables_and_may_run_again(service: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with fresh_database() as url:
        monkeypatch.setenv(f"{service.replace('-', '_').upper()}_DATABASE_URL", url.get_secret_value())
        assert launcher.main(["migrate", service]) == 0
        assert launcher.main(["migrate", service]) == 0
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            assert connection.execute("SELECT to_regclass('stored_replies') IS NOT NULL").fetchone() == (True,)


@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api"])
def test_prune_replies_forgets_the_old_ones(
    service: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with fresh_database() as url:
        monkeypatch.setenv(f"{service.replace('-', '_').upper()}_DATABASE_URL", url.get_secret_value())
        assert launcher.main(["migrate", service]) == 0
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            connection.execute(
                "INSERT INTO stored_replies (event_id, body, created_at, created_by)"
                " SELECT gen_random_uuid(), '', now() - make_interval(days => age), 'a test'"
                " FROM generate_series(0, 20) age"
            )
        assert launcher.main(["prune-replies", service, "--older-than-days", "14"]) == 0
    assert capsys.readouterr().out == f"{service}: 7 stored replies forgotten\n"


@pytest.mark.parametrize("days", [[], ["--older-than-days", "0"], ["--older-than-days", "-1"]])
def test_prune_replies_needs_an_age(days: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        launcher.main(["prune-replies", "sourcing", *days])
    assert stopped.value.code == 2


def test_migrate_needs_its_database(capsys: pytest.CaptureFixture[str]) -> None:
    assert launcher.main(["migrate", "story-desk"]) == 1
    assert "STORY_DESK_DATABASE_URL: " in capsys.readouterr().err


def test_migrate_refuses_the_service_without_a_database() -> None:
    with pytest.raises(SystemExit) as stopped:
        launcher.main(["migrate", "fetcher"])
    assert stopped.value.code == 2


def test_the_example_source_list_is_good() -> None:
    assert launcher.main(["check-sources", str(EXAMPLES / "sources.yaml")]) == 0


def test_a_bad_entry_is_told_with_its_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    listed = tmp_path / "sources.yaml"
    listed.write_text("sources:\n  - id: a\n    url: ftp://a.example\n    kind: feed\n", encoding="utf-8")

    assert launcher.main(["check-sources", str(listed)]) == 1

    assert capsys.readouterr().err.startswith(f"{listed}:2: ")


@pytest.fixture
def model_stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The model's stand-in of the example stack, and Story desk's settings for it."""
    stub = runpy.run_path(str(EXAMPLES / "model-stub/server.py"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub["Model"])
    Thread(target=server.serve_forever, daemon=True).start()
    for setting, value in MODEL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    monkeypatch.setenv("STORY_DESK_MODEL_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    yield
    server.shutdown()
    server.server_close()


@pytest.mark.usefixtures("model_stub")
def test_evaluate_placement_prints_what_the_judge_gets_wrong(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no database, and with the pairs of this checkout."""
    monkeypatch.chdir(ROOT)
    assert launcher.main(["evaluate-placement"]) == 0
    said = capsys.readouterr().out
    assert said.startswith("judge judge-1, embeddings embed-1, nearest_k 5, max_distance 0.35, 45 pairs\n")
    assert re.search(r"^wrong split  tidewater-release: same, judged new$", said, re.MULTILINE), "it compares words"
    assert re.search(r"^[0-9]+ wrong joins \(news lost\), [0-9]+ wrong splits \(news repeated\)$", said, re.MULTILINE)


def test_evaluate_placement_says_why_it_cannot_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launcher.main(["evaluate-placement"]) == 1
    said = capsys.readouterr().err
    assert all(f"  {setting}: " in said for setting in MODEL_SETTINGS)
    assert "DATABASE" not in said

    for setting, value in MODEL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    assert launcher.main(["evaluate-placement", "--pairs", str(tmp_path / "none.yaml")]) == 1
    assert capsys.readouterr().err.startswith(f"{tmp_path / 'none.yaml'}: cannot be read: ")

    assert (
        launcher.main(["evaluate-placement", "--pairs", str(ROOT / "services/story_desk/evaluation/pairs.yaml")]) == 1
    )
    assert capsys.readouterr().err.endswith("the model endpoint is unavailable\n")

    monkeypatch.setenv("STORY_DESK_TRACING", "langfuse")
    assert launcher.main(["evaluate-placement"]) == 1
    assert "\n  Value error, STORY_DESK_TRACING=langfuse needs STORY_DESK_LANGFUSE_HOST" in capsys.readouterr().err
