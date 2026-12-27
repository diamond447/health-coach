"""Reading the stored weekly healthspan, shared by the MCP tools and the web app."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import Connection, text

from health_coach.analytics.healthspan import CHANGE_WEEKS, change_over_quarter


def quarter_change(conn: Connection, week_start: dt.date) -> dict[str, Any] | None:
    """How the biological age delta of a stored week moved over the quarter before it.

    None when there is no comparable week: not stored, another algorithm version, or too
    few factors with data in both."""
    pair = conn.execute(
        text(
            "SELECT a.factors AS now, b.factors AS before "
            "FROM healthspan_weekly a JOIN healthspan_weekly b "
            "  ON b.week_start = :before AND b.algo_version = a.algo_version "
            "WHERE a.week_start = :now"
        ),
        {"now": week_start, "before": week_start - dt.timedelta(weeks=CHANGE_WEEKS)},
    ).one_or_none()
    change = change_over_quarter(pair.now, pair.before) if pair else None
    return change.to_dict() if change else None
