"""What a service's logins file may hold: only the scopes that service serves (the rest of the loader is tested through
Consumer API's, ``services/consumer_api/tests/test_feed.py``)."""

from pathlib import Path

import pytest

from logins import LoginsFileError, load_logins

HASH = "a" * 64


def test_a_scope_the_service_does_not_serve_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "logins.yaml"
    path.write_text(f"- name: reader\n  scope: feed\n  password_sha256: {HASH}\n")
    with pytest.raises(LoginsFileError, match=r"0\.scope: not one of author"):
        load_logins(path, scopes={"author"})


def test_a_served_scope_is_read(tmp_path: Path) -> None:
    path = tmp_path / "logins.yaml"
    path.write_text(f"- name: hermes\n  scope: author\n  password_sha256: {HASH}\n")
    (login,) = load_logins(path, scopes={"author"})
    assert (login.name, login.scope) == ("hermes", "author")
