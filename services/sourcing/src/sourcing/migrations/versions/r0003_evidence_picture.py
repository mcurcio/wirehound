"""The preview picture and what the page refuses, beside the evidence's text. Evidence held before has neither."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.add_column("evidence", sa.Column("image", sa.Text(), nullable=True))
    op.add_column("evidence", sa.Column("refuses", JSONB(), nullable=False, server_default="[]"))
    op.alter_column("evidence", "refuses", server_default=None)
