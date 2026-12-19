"""A story says as much as it needs, with its picture: the held evidence keeps the picture and what the page refuses
(evidence held before has neither), and a story's summary becomes a ``contracts.published.Summary``: the lines a story
held become its opening, and a story that held none holds no summary (``NULL``), never an empty one. The columns are
``story_desk.adapters.tables``'s; ``tests/test_app.py`` holds the two together."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.add_column("held_evidence", sa.Column("image", sa.String(), nullable=True))
    op.add_column("held_evidence", sa.Column("refuses", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.alter_column("held_evidence", "refuses", server_default=None)
    op.alter_column("stories", "summary", nullable=True)
    op.execute(
        "UPDATE stories SET summary = CASE WHEN jsonb_array_length(summary) = 0 THEN NULL"
        " ELSE jsonb_build_object('opening', summary, 'keyPoints', '[]'::jsonb) END"
        " WHERE jsonb_typeof(summary) = 'array'"
    )
