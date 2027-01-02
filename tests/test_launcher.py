"""The command line, as an operator runs it."""

import re
import runpy
import shutil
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
from sameness import files

ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples"
MODEL_SETTINGS = {
    "STORY_DESK_MODEL_BASE_URL": "http://127.0.0.1:9/v1",  # nobody is there
    "STORY_DESK_MODEL_API_KEY": "a key",
    "STORY_DESK_JUDGE_MODEL": "judge-1",
    "STORY_DESK_EMBED_MODEL": "embed-1",
}
DIGEST_MODEL_SETTINGS = {
    "DIGEST_DESK_MODEL_BASE_URL": "http://127.0.0.1:9/v1",
    "DIGEST_DESK_MODEL_API_KEY": "a key",
    "DIGEST_DESK_DIGEST_MODEL": "digest-1",
    "DIGEST_DESK_VERIFY_MODEL": "verify-1",
}
INTEREST_MODEL_SETTINGS = {
    "INTEREST_DESK_MODEL_BASE_URL": "http://127.0.0.1:9/v1",
    "INTEREST_DESK_MODEL_API_KEY": "a key",
    "INTEREST_DESK_JUDGE_MODEL": "judge-1",
    "INTEREST_DESK_EMBED_MODEL": "embed-1",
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
    authors = tmp_path / "authors.yaml"
    authors.write_text(f"- {{name: hermes, scope: author, password_sha256: '{'0' * 64}'}}\n", encoding="utf-8")
    monkeypatch.setenv("INTEREST_DESK_CONSUMERS_FILE", str(authors))
    for setting, value in {
        "TOKEN": "a token",
        "STORIES_URL": "http://consumer-api.example",
        "STORIES_USER": "hermes",
        "STORIES_PASSWORD": "a password",
        "DESK_URL": "http://interest-desk.example",
        "DESK_USER": "hermes",
        "DESK_PASSWORD": "a password",
    }.items():
        monkeypatch.setenv(f"AUTHOR_TOOLS_{setting}", value)
    for service in ("SOURCING", "STORY_DESK", "CONSUMER_API", "INTEREST_DESK", "DIGEST_DESK"):
        monkeypatch.setenv(f"{service}_DATABASE_URL", "postgresql+psycopg://nobody@localhost:1/none")
        monkeypatch.setenv(f"{service}_HOP_TOKEN", "a token")
    monkeypatch.setenv("SOURCING_FETCHER_URL", "http://fetcher.example")
    monkeypatch.setenv("SOURCING_SOURCE_LIST", str(EXAMPLES / "sources.yaml"))
    monkeypatch.setenv("FETCHER_USER_AGENT", "a test")
    for setting, value in (MODEL_SETTINGS | INTEREST_MODEL_SETTINGS | DIGEST_MODEL_SETTINGS).items():
        monkeypatch.setenv(setting, value)
    monkeypatch.setenv("CONSUMER_API_CONSUMERS_FILE", str(consumers))
    monkeypatch.setenv("CONSUMER_API_FEED_ID", "urn:example:news")
    monkeypatch.setenv("CONSUMER_API_PUBLIC_URL", "http://news.example")


@pytest.mark.usefixtures("settings")
@pytest.mark.parametrize(
    "service", ["sourcing", "fetcher", "story-desk", "consumer-api", "interest-desk", "author-tools", "digest-desk"]
)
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
@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api", "interest-desk", "digest-desk"])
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


@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api", "interest-desk", "digest-desk"])
def test_migrate_makes_the_tables_and_may_run_again(service: str, monkeypatch: pytest.MonkeyPatch) -> None:
    with fresh_database() as url:
        monkeypatch.setenv(f"{service.replace('-', '_').upper()}_DATABASE_URL", url.get_secret_value())
        assert launcher.main(["migrate", service]) == 0
        assert launcher.main(["migrate", service]) == 0
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            assert connection.execute("SELECT to_regclass('stored_replies') IS NOT NULL").fetchone() == (True,)


@pytest.mark.parametrize("service", ["sourcing", "story-desk", "consumer-api", "interest-desk", "digest-desk"])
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


def test_republish_puts_the_held_articles_in_the_outbox(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with fresh_database() as url:
        monkeypatch.setenv("SOURCING_DATABASE_URL", url.get_secret_value())
        assert launcher.main(["migrate", "sourcing"]) == 0
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            for name, age in (("a", 1), ("b", 30)):
                connection.execute(
                    "INSERT INTO items (item_id, link, source_id, publisher, created_at, created_by, updated_at,"
                    " updated_by) VALUES (%s, %s, 'feed', 'example.com', now(), 't', now(), 't')",
                    (name * 64, f"https://example.com/{name}"),
                )
                connection.execute(
                    "INSERT INTO evidence (item_id, revision, title, text, readable, image, refuses, title_since,"
                    " source_titles, created_at, created_by, updated_at, updated_by)"
                    " VALUES (%s, 2, 'A title', 'A line.', true, NULL, '[]', 1, '[]', now(), 't',"
                    " now() - make_interval(days => %s), 't')",
                    (name * 64, age),
                )
        assert launcher.main(["republish", "sourcing", "--layer", "articles", "--since", "2000-01-01T00:00Z"]) == 0
        with psycopg.connect(url.get_secret_value().replace("+psycopg", "")) as connection:
            assert connection.execute("SELECT count(*) FROM outbox").fetchone() == (2,)
    assert capsys.readouterr().out == "sourcing: 2 articles put in the outbox; the next ticks send them\n"


@pytest.mark.parametrize("since", [[], ["--since", "2026-12-20T09:00"], ["--since", "yesterday"]])
def test_republish_needs_a_time_with_its_offset(since: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        launcher.main(["republish", "sourcing", "--layer", "articles", *since])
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
def stub_url() -> Iterator[str]:
    """The model's stand-in of the example stack, running: its address, up to and with ``/v1``."""
    stub = runpy.run_path(str(EXAMPLES / "model-stub/server.py"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub["Model"])
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()
    server.server_close()


@pytest.fixture
def model_stub(stub_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The model's stand-in, and Story desk's model settings for it."""
    for setting, value in MODEL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    monkeypatch.setenv("STORY_DESK_MODEL_BASE_URL", stub_url)
    monkeypatch.delenv("TRACER", raising=False)


def test_the_model_stub_matches_any_title_of_a_report_with_any_title_of_a_lead() -> None:
    place = runpy.run_path(str(EXAMPLES / "model-stub/server.py"))["place"]
    released = "Harbor DB 3.1 released"
    lead = {"id": "story-1", "lead": {"titles": ["", released]}}

    joined = place({"report": {"titles": ["Other", released]}, "candidates": [lead]})
    assert joined["answer"]["verdict"] == "same"
    assert joined["answer"]["story_id"] == "story-1"
    founded = place({"report": {"titles": ["", released]}, "candidates": []})
    assert founded["answer"]["happening"] == released, "an empty title says nothing"


@pytest.mark.usefixtures("model_stub")
def test_store_eval_runs_every_shipped_case_on_a_scratch_store_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = files.seed_cases()
    with fresh_database() as url:
        monkeypatch.setenv("STORE_EVAL_DATABASE_URL", url.get_secret_value())
        assert launcher.main(["store-eval"]) == 0
        said = capsys.readouterr().out
        assert re.match(
            rf"judge judge-1, embeddings embed-1, finder sha256:\w+, version {files.DEFAULT_VERSION}, "
            rf"{len(cases)} cases\n",
            said,
        )
        assert re.search(r"^\d+ wrong joins \(news lost\), \d+ wrong splits \(news repeated\)$", said, re.MULTILINE)
        listed = [line.rsplit(maxsplit=1)[-1] for line in said.split("\n\n", 1)[1].splitlines()[1:]]
        assert listed == sorted(case.id for case in cases)

        assert launcher.main(["store-eval"]) == 1
        told = capsys.readouterr()
        assert (
            told.err
            == "store-eval cannot run: the store holds placements: the store eval runs on an empty scratch store only\n"
        )
        assert told.out == ""


def test_placing_report_reads_the_desks_own_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for setting in ("STORY_DESK_DATABASE_URL", "STORY_DESK_EMBED_MODEL"):
        monkeypatch.delenv(setting, raising=False)
    assert launcher.main(["placing-report"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("placing-report cannot start:\n")
    assert "STORY_DESK_DATABASE_URL" in said
    assert "STORY_DESK_EMBED_MODEL" in said

    with fresh_database() as url:
        monkeypatch.setenv("STORY_DESK_DATABASE_URL", url.get_secret_value())
        monkeypatch.setenv("STORY_DESK_EMBED_MODEL", "embed-1")
        assert launcher.main(["migrate", "story-desk"]) == 0
        capsys.readouterr()
        assert launcher.main(["placing-report"]) == 0
        assert capsys.readouterr().out == "no placement the judge was asked for\n"


def test_store_eval_names_each_setting_it_lacks_by_its_own_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for setting in (*MODEL_SETTINGS, "STORE_EVAL_DATABASE_URL", "TRACER"):
        monkeypatch.delenv(setting, raising=False)
    assert launcher.main(["store-eval"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("store-eval cannot start:\n")
    assert all(f"\n  {setting}: " in said for setting in (*MODEL_SETTINGS, "STORE_EVAL_DATABASE_URL"))
    assert "STORY_DESK_STORE_EVAL" not in said

    for setting, value in MODEL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    monkeypatch.setenv("STORE_EVAL_DATABASE_URL", "postgresql+psycopg://eval:hunter2@db/eval")
    monkeypatch.setenv("TRACER", "langfuse")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "hunter3")
    assert launcher.main(["store-eval"]) == 1
    said = capsys.readouterr().err
    assert said == "store-eval cannot start:\n  Value error, TRACER=langfuse needs LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY\n"
    assert "hunter" not in said


def test_judge_version_prints_the_fingerprint_of_a_bundle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    default = Path(files.__file__).parent / "default"
    assert launcher.main(["judge-version", str(default)]) == 0
    assert capsys.readouterr().out == f"{files.DEFAULT_VERSION}\n"

    shutil.copytree(default, tmp_path / "bundle")
    (tmp_path / "bundle" / "guide.md").unlink()
    assert launcher.main(["judge-version", str(tmp_path / "bundle")]) == 1
    told = capsys.readouterr()
    assert told.err == f"{tmp_path / 'bundle'}: missing-file: guide.md missing\n"
    assert told.out == ""


def test_the_shipped_seed_cases_hold_pr_2s_pairs_relabelled_and_the_alias_cases() -> None:
    cases = {case.id: case for case in files.seed_cases()}
    # Another version of a program is new; what is caused by or changes the first follows it.
    labelled = {
        "tidewater-release": "same",
        "larkspur-next": "new",
        "wren-model-sizes": "new",
        "heron-patch": "follows",
        "gannet-rumour": "follows",
        "nimbus-outage": "follows",
        "orrery-twice": "new",
    }
    assert {case_id: cases[case_id].label for case_id in labelled} == labelled
    assert len(cases) >= 9 + 45
    assert sum(case.aliases for case in cases.values()) >= 6
    links = [link for case in cases.values() for link in {case.first.link, case.second.link}]
    assert len(links) == len(set(links)), "no link is in two cases; a second with its first's link is its revision"


def test_evals_setup_names_each_missing_setting_and_never_a_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("EVALS_JUDGE_MODEL", "EVALS_LLM_BASE_URL", "EVALS_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EVALS_SAMPLING", "2")
    assert launcher.main(["evals-setup"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("evals-setup cannot start:\n")
    for name in ("EVALS_JUDGE_MODEL", "EVALS_LLM_BASE_URL", "EVALS_LLM_API_KEY", "EVALS_SAMPLING"):
        assert name in said


@pytest.mark.parametrize("command", [["evals-check"], ["evals-queue", "--days", "7", "--size", "15"]])
def test_an_evals_command_names_the_missing_langfuse_project(
    command: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert launcher.main(command) == 1
    said = capsys.readouterr().err
    for name in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        assert name in said


DIGEST_EVAL_SETTINGS = {
    "DIGEST_DESK_MODEL_BASE_URL": "http://127.0.0.1:9/v1",  # nobody is there
    "DIGEST_DESK_MODEL_API_KEY": "a key",
    "DIGEST_DESK_VERIFY_MODEL": "verify-1",
    "DIGEST_EVAL_EMBED_MODEL": "embed-1",
}


@pytest.fixture
def digest_eval_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for setting, value in DIGEST_EVAL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    for name in (
        "LANGFUSE_HOST",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "EVALS_LLM_BASE_URL",
        "EVALS_LLM_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.usefixtures("digest_eval_settings")
def test_digest_eval_compares_the_models_on_the_traps_and_never_asks_twice(
    stub_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "eval.json"
    monkeypatch.setenv("DIGEST_DESK_MODEL_BASE_URL", stub_url)
    assert launcher.main(["digest-eval", "--models", "big,mid,small", "--out", str(out)]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said[0] == f"5 cases (5 traps, 0 traced), verify verify-1, embeddings embed-1, judge none; answers in {out}"
    assert said[1].split()[0] == "model"
    assert [line.split()[0] for line in said[2:5]] == ["big", "mid", "small"]
    assert said[-1] == "no model passes", "the stub states each passage's first words: it misses the traps' figures"

    # Every answer is in the file: a second run asks nobody, and tells the same.
    monkeypatch.setenv("DIGEST_DESK_MODEL_BASE_URL", "http://127.0.0.1:9/v1")
    assert launcher.main(["digest-eval", "--models", "big,mid,small", "--out", str(out)]) == 0
    again = capsys.readouterr().out.splitlines()
    assert again == [f"the cases of {out}: delete it for a new sample", *said]


@pytest.mark.usefixtures("digest_eval_settings")
def test_digest_eval_names_each_setting_it_lacks_and_never_a_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("DIGEST_DESK_VERIFY_MODEL", "DIGEST_EVAL_EMBED_MODEL"):
        monkeypatch.delenv(name)
    assert launcher.main(["digest-eval", "--models", "a,b,c"]) == 1
    said = capsys.readouterr().err
    assert said.startswith("digest-eval cannot start:\n")
    assert all(f"\n  {name}: " in said for name in ("DIGEST_DESK_VERIFY_MODEL", "DIGEST_EVAL_EMBED_MODEL"))
    assert "a key" not in said

    for setting, value in DIGEST_EVAL_SETTINGS.items():
        monkeypatch.setenv(setting, value)
    assert launcher.main(["digest-eval", "--models", "a,b,c", "--judge-model", "judge-1"]) == 1
    said = capsys.readouterr().err
    assert all(f"\n  {name}: " in said for name in ("EVALS_LLM_BASE_URL", "EVALS_LLM_API_KEY"))

    monkeypatch.setenv("LANGFUSE_HOST", "http://langfuse.example")
    assert launcher.main(["digest-eval", "--models", "a,b,c"]) == 1
    said = capsys.readouterr().err
    assert all(name in said for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"))


@pytest.mark.parametrize("models", ["a,,b,c", "a,a,b", ""])
def test_digest_eval_needs_each_model_once(models: str) -> None:
    with pytest.raises(SystemExit):
        launcher.main(["digest-eval", "--models", models])


@pytest.mark.parametrize("models", ["a", "a,b"])
def test_digest_eval_needs_three_models_and_says_why(models: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        launcher.main(["digest-eval", "--models", models])
    said = capsys.readouterr().err
    assert "3 models at least" in said
    assert "with two neither can miss one" in said


STORY_EVAL = ["story-eval", "--models", "local,luna", "--judge-model", "judge-1"]
WINDOW = ["--from", "2026-12-21T22:00:00+00:00", "--until", "2026-12-22T18:00:00+00:00"]


@pytest.fixture
def story_eval_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "LANGFUSE_HOST": "http://127.0.0.1:9",
        "LANGFUSE_PUBLIC_KEY": "pk",
        "LANGFUSE_SECRET_KEY": "a secret",
        "EVALS_LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "EVALS_LLM_API_KEY": "a key",
        "EVALS_CANDIDATES_LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "EVALS_CANDIDATES_LLM_API_KEY": "a candidates' key",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.usefixtures("story_eval_settings")
def test_story_eval_names_each_setting_it_lacks_and_never_a_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("EVALS_LLM_API_KEY")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")
    assert launcher.main([*STORY_EVAL, *WINDOW]) == 1
    said = capsys.readouterr().err
    assert said.startswith("story-eval cannot start:\n")
    assert "LANGFUSE_PUBLIC_KEY" in said
    assert "a secret" not in said


@pytest.mark.usefixtures("story_eval_settings")
def test_story_eval_needs_the_candidates_own_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The candidates' calls and the judges' go out on separate keys, so each can be capped by itself."""
    monkeypatch.delenv("EVALS_CANDIDATES_LLM_API_KEY")
    assert launcher.main([*STORY_EVAL, *WINDOW]) == 1
    said = capsys.readouterr().err
    assert "EVALS_CANDIDATES_LLM_API_KEY" in said
    assert "a key" not in said


@pytest.mark.usefixtures("story_eval_settings")
def test_story_eval_never_sends_its_calls_to_the_live_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "sdk-experiment")
    assert launcher.main([*STORY_EVAL, *WINDOW]) == 1
    assert "the live traces' environment cannot be 'sdk-experiment'" in capsys.readouterr().err


@pytest.mark.usefixtures("story_eval_settings")
def test_story_eval_needs_a_window_that_ends_after_it_starts(capsys: pytest.CaptureFixture[str]) -> None:
    assert launcher.main([*STORY_EVAL, "--from", WINDOW[3], "--until", WINDOW[1]]) == 1
    assert "--until must come after --from" in capsys.readouterr().err
