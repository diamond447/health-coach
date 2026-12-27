"""a gym session tracked by both openGym and the watch counts once

Revision ID: 0014
Revises: 0013

v_exercise is exercise_sessions without deleted rows and without the watch's record of a
workout that openGym has too: one without distance, spent mostly inside a strength
session. v_daily and daily_range() read their exercise minutes from it.
"""

import importlib
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HERE = Path(__file__).parent
TABLE = "exercise_sessions\n    WHERE deleted_at IS NULL"

V_EXERCISE = """
CREATE VIEW v_exercise AS
SELECT e.*
FROM exercise_sessions e
WHERE e.deleted_at IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM strength_sessions s
      WHERE coalesce(e.distance_km, 0) = 0
        AND s.end_ts IS NOT NULL  -- least() would skip it and match any later workout
        AND s.local_date BETWEEN e.local_date - 1 AND e.local_date + 1
        AND least(e.end_ts, s.end_ts) - greatest(e.start_ts, s.start_ts)
            > (e.end_ts - e.start_ts) / 2
  );
COMMENT ON VIEW v_exercise IS
  'Workouts other than strength sessions, without the watch copies of gym sessions.';
GRANT SELECT ON v_exercise TO coach_ro, coach_rw, ingest, grafana_ro;
"""


def _definitions() -> list[str]:
    """v_daily (revision 0004) and daily_range (0013), as CREATE OR REPLACE."""
    r0004 = importlib.import_module("health_coach.db.migrations.versions.0004_session_timezone")
    v_daily = r0004._v_daily().replace(r0004.FIXED_TODAY, "CURRENT_DATE")
    sql = (HERE / "0013_daily_range.sql").read_text()
    start = sql.index("CREATE FUNCTION daily_range")
    end = sql.index("$$;", start) + 3
    daily_range = sql[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    return [v_daily, daily_range]


def upgrade() -> None:
    op.execute(V_EXERCISE)
    for sql in _definitions():
        assert sql.count(TABLE) == 1
        op.execute(sql.replace(TABLE, "v_exercise\n    WHERE true"))


def downgrade() -> None:
    for sql in _definitions():
        op.execute(sql)
    op.execute("DROP VIEW v_exercise")
