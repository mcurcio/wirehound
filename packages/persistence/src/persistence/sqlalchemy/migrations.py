"""Alembic, run by the operator command ``<cli> migrate <service>`` before the service starts (never at app start)."""

from pathlib import Path

from pydantic import SecretStr


def upgrade_to_head(url: SecretStr, script_location: Path) -> None:
    """Apply every revision in ``script_location`` (the service's ``migrations`` directory)."""
    raise NotImplementedError
