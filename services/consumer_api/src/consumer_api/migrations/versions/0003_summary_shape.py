"""A story's summary becomes a ``contracts.published.Summary``, as ``news.story.changed.v2`` sends it: the lines a story
held become its opening (each a ``CitedLine`` that cites nothing), and a story that held none holds no summary
(``NULL``), never an empty one."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.alter_column("view_stories", "summary", nullable=True)
    op.execute(
        "UPDATE view_stories SET summary = CASE WHEN jsonb_array_length(summary) = 0 THEN NULL"
        " ELSE jsonb_build_object('opening', (SELECT jsonb_agg(jsonb_build_object('line', line))"
        " FROM jsonb_array_elements(summary) AS line), 'keyPoints', '[]'::jsonb) END"
        " WHERE jsonb_typeof(summary) = 'array'"
    )
