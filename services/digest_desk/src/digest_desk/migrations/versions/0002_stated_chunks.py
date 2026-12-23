"""A chunk is kept once its facts are stated, before they are verified. Chunks held before were stored only once
verified, so they are; new rows always say which they are, so no default stays."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column("chunks", sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.alter_column("chunks", "verified", server_default=None)
