"""The release job's own shell steps, run as they stand in the workflow, with stand-ins for ``gh`` and ``docker``: what
a run does when an earlier one stopped half way."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "ci.yml"
IMAGE = "ghcr.io/someone/project"

# Each stand-in writes down its arguments. What is published already is a file of the folder `there`.
GH = """#!/bin/bash
echo "gh $*" >>calls
case "$2" in
  view) [[ -e there/$3 ]] ;;
  create) [[ ! -e refused ]] ;;
esac
"""
DOCKER = """#!/bin/bash
echo "docker $*" >>calls
case "$3" in
  inspect) [[ -e there/${4##*:} ]] ;;
esac
"""


class Run:
    """One commit, checked out, and the steps of a job that runs on it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        (folder / "there").mkdir()
        (folder / "bin").mkdir()
        for name, script in (("gh", GH), ("docker", DOCKER)):
            (folder / "bin" / name).write_text(script)
            (folder / "bin" / name).chmod(0o755)
        self.git("init", "--quiet")
        self.commit()

    def git(self, *arguments: str) -> str:
        identity = ("-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false")
        command = ["git", *identity, *arguments]
        return subprocess.run(command, cwd=self.folder, check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603

    def commit(self) -> None:
        self.git("commit", "--quiet", "--allow-empty", "--message", "feat: something")

    def published(self, name: str) -> None:
        (self.folder / "there" / name).touch()

    def step(self, job: str, name: str, **environment: str) -> int:
        """The step's exit status, under the shell options that GitHub gives ``shell: bash``."""
        steps = yaml.safe_load(WORKFLOW.read_text())["jobs"][job]["steps"]
        [script] = [step["run"] for step in steps if step.get("name", "").startswith(name)]
        return subprocess.run(  # noqa: S603
            ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=self.folder,
            check=False,
            env={
                "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}",
                "GITHUB_SHA": self.git("rev-parse", "HEAD"),
                "GITHUB_REPOSITORY": "Someone/Project",
                "GITHUB_OUTPUT": str(self.folder / "output"),
                **environment,
            },
        ).returncode

    def read(self, name: str) -> str:
        file = self.folder / name
        return file.read_text() if file.exists() else ""


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_a_tag_that_an_earlier_run_left_without_a_release_gets_both(run: Run) -> None:
    run.git("tag", "v1.2.3")
    assert run.step("release", "Read the version") == 0
    assert "gh release create v1.2.3 --verify-tag" in run.read("calls")
    assert run.read("output") == "version=1.2.3\n"


def test_a_release_that_is_there_is_not_made_again(run: Run) -> None:
    run.git("tag", "v1.2.3")
    run.published("v1.2.3")
    assert run.step("release", "Read the version") == 0
    assert "create" not in run.read("calls")
    assert run.read("output") == "version=1.2.3\n"


def test_a_release_that_cannot_be_made_fails_the_job(run: Run) -> None:
    run.git("tag", "v1.2.3")
    (run.folder / "refused").touch()
    assert run.step("release", "Read the version") != 0
    assert run.read("output") == ""


def test_a_commit_without_a_version_publishes_none(run: Run) -> None:
    run.git("tag", "v1.2.3")
    run.commit()
    assert run.step("release", "Read the version") == 0
    assert run.read("calls") == run.read("output") == ""


def test_a_version_is_put_on_the_commits_image(run: Run) -> None:
    assert run.step("publish", "Tag the image", VERSION="1.2.3") == 0
    sha = run.git("rev-parse", "HEAD")
    assert f"create --prefer-index=false --tag {IMAGE}:1.2.3 {IMAGE}:sha-{sha}" in run.read("calls")


def test_a_published_version_is_never_moved(run: Run) -> None:
    run.published("1.2.3")
    assert run.step("publish", "Tag the image", VERSION="1.2.3") == 0
    assert "create" not in run.read("calls")
