"""Acute:chronic training load, one definition for the coach and the web app."""

import datetime as dt

from sqlalchemy import Connection, text

from health_coach.mcp_server.common import today

# With fewer days the ratio says how much was measured, not how much was trained.
MIN_DAYS = 14
MIN_DAYS_LAST_WEEK = 4


def load_ratio(conn: Connection, day: dt.date) -> float | None:
    """Mean daily load of the last 7 days over that of the last 28, up to `day`.

    The load is cardio + muscular load from daily_scores, not strain: strain is its 0-21
    curve, on which twice the training is nowhere near twice the number. Days without a
    score are left out, and so is today, which is not over yet.
    """
    end = min(day, today() - dt.timedelta(days=1))
    row = conn.execute(
        text(
            "SELECT avg(load) FILTER (WHERE local_date > :week_before) AS acute, "
            "       count(load) FILTER (WHERE local_date > :week_before) AS acute_days, "
            "       avg(load) AS chronic, count(load) AS days "
            "FROM (SELECT local_date, "
            "             coalesce(cardio_load, 0) + coalesce(muscular_load, 0) AS load "
            "      FROM daily_scores "
            "      WHERE strain IS NOT NULL AND local_date BETWEEN :start AND :end) d"
        ),
        {
            "start": end - dt.timedelta(days=27),
            "week_before": end - dt.timedelta(days=7),
            "end": end,
        },
    ).one()
    if row.days < MIN_DAYS or row.acute_days < MIN_DAYS_LAST_WEEK or not row.chronic:
        return None
    return round(float(row.acute / row.chronic), 2)
