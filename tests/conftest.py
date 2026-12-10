"""How the suite shares out work under ``pytest -n``."""

import pytest
from xdist.scheduler import LoadScopeScheduling  # type: ignore[import-untyped]

END_TO_END = "tests/e2e/"


class _OneStack(LoadScopeScheduling):  # type: ignore[misc]
    """Every end-to-end test on one worker, because they share one stack (and stop parts of it); any other test
    anywhere."""

    def _split_scope(self, nodeid: str) -> str:
        return END_TO_END if nodeid.startswith(END_TO_END) else nodeid


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config: pytest.Config, log: object) -> LoadScopeScheduling:
    return _OneStack(config, log)
