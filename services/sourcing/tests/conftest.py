"""Async tests run on asyncio, the loop the services run on."""

import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
