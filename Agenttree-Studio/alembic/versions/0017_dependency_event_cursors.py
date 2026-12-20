"""Expose saved dependency outcomes without reassigning issued cursors."""

from alembic import op
from sqlalchemy import inspect, text

revision = "0017_dependency_event_cursors"
down_revision = "0016_chat_uploads"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    tables = inspect(connection)
    if not tables.has_table("trace_events") or not tables.has_table("runs"):
        return
    if "status" not in {column["name"] for column in tables.get_columns("runs")}:
        # Partial pre-baseline fixtures have no recorded run lifecycle.
        return
    connection.execute(text("""
        WITH next_ids AS (
            SELECT missing.id,
                   COALESCE((
                       SELECT MAX(prior.core_sequence) FROM trace_events AS prior
                       WHERE prior.run_id = missing.run_id
                   ), 0) + ROW_NUMBER() OVER (
                       PARTITION BY missing.run_id ORDER BY missing.sequence, missing.id
                   ) AS cursor_id
            FROM trace_events AS missing
            JOIN runs ON runs.id = missing.run_id
            WHERE runs.status IN ('completed', 'failed', 'cancelled')
              AND missing.core_sequence IS NULL
              AND missing.event_type IN ('subtask.dependency.completed', 'subtask.dependency.blocked')
        )
        UPDATE trace_events
        SET core_sequence = next_ids.cursor_id
        FROM next_ids
        WHERE trace_events.id = next_ids.id
    """))


def downgrade():
    # Existing clients may have seen the backfilled IDs. Leave them stable.
    pass
