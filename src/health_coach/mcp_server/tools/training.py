"""Group 5: the local mirror of the workout log."""

import datetime as dt
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import text

from health_coach.db.engine import Role, get_engine
from health_coach.mcp_server.common import (
    READ,
    add_tool,
    date_range,
    tabular,
)


def get_workout_log(
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict[str, Any]:
    """Strength sessions with all sets from the local mirror of openGym (default: last 7
    days). Warm-up sets are flagged."""
    s, e = date_range(start, end)
    with get_engine(Role.ro).connect() as conn:
        rows = conn.execute(
            text(
                "SELECT s.local_date, s.routine_name, s.day_name, x.name AS exercise, ss.set_no, "
                "ss.reps, ss.weight_kg, ss.rir, ss.is_warmup, s.notes "
                "FROM strength_sets ss JOIN strength_sessions s ON s.id = ss.session_id "
                "JOIN exercises x ON x.id = ss.exercise_id "
                "WHERE s.local_date BETWEEN :s AND :e "
                "ORDER BY s.local_date, s.start_ts NULLS LAST, s.id, ss.exercise_id, ss.set_no"
            ),
            {"s": s, "e": e},
        ).all()
    return tabular(rows)


def register(server: MCPServer) -> None:
    add_tool(server, get_workout_log, READ)
