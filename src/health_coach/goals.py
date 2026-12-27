"""Progress of goals, one definition for the coach and the web app."""

import datetime as dt
import math
import statistics
from typing import Any

from sqlalchemy import Connection, text

from health_coach.mcp_server.common import jsonable, today

# Columns of v_daily a goal can follow, with the direction that is better: 1 up, -1 down,
# 0 whichever way the target lies from the start.
DAILY_METRICS = {
    "weight_kg": 0,
    "body_fat_pct": 0,
    "steps": 1,
    "sleep_min": 1,
    "resting_hr": -1,
    "hrv_rmssd_ms": 1,
}
E1RM = "e1rm:"  # + exercise id

# The pace needs a few readings over a while, or it only says how noisy they are.
MIN_READINGS = 5
MIN_SPAN_DAYS = 14

type Points = list[tuple[dt.date, float]]


def _level(points: Points, day: dt.date, best: bool) -> float | None:
    """Where the metric stood on `day`: the mean of the 7 days up to the last reading, for a
    lift the best of 28, because not every session is a heavy one."""
    past = [p for p in points if p[0] <= day]
    if not past:
        return None
    since = past[-1][0] - dt.timedelta(days=27 if best else 6)
    values = [v for d, v in past if d >= since]
    return max(values) if best else statistics.fmean(values)


def _pace(points: Points, day: dt.date, days: int) -> tuple[float, float] | None:
    """Least-squares change per day over the last `days` days, and its standard error."""
    recent = [((d - day).days, v) for d, v in points if (day - d).days < days]
    if len(recent) < MIN_READINGS or recent[-1][0] - recent[0][0] < MIN_SPAN_DAYS:
        return None
    x, y = zip(*recent, strict=True)
    slope, intercept = statistics.linear_regression(x, y)
    residuals = sum((v - intercept - slope * d) ** 2 for d, v in recent)
    return slope, math.sqrt(residuals / (len(x) - 2) / (statistics.pvariance(x) * len(x)))


def evaluate(
    metric: str,
    points: Points,
    target: float,
    created: dt.date,
    deadline: dt.date | None,
    day: dt.date,
) -> dict[str, Any]:
    """Progress on `day` from the readings (date, value), sorted by date."""
    lift = metric.startswith(E1RM)
    current = _level(points, day, lift)
    if current is None:
        return {}
    # A goal set before the first reading starts at the first ones.
    start = _level(points, max(created, points[0][0]), lift)
    assert start is not None
    sign = 1 if lift else DAILY_METRICS[metric]
    if sign == 0:
        sign = 1 if target > start else -1
    way = (target - start) * sign
    result: dict[str, Any] = {
        "start": round(start, 1),
        "current": round(current, 1),
        "last_reading": max(d for d, _ in points if d <= day),
        "pct": round((current - start) * sign / way * 100) if way > 0 else None,
    }
    # Lifts are trained once or twice a week, so their pace needs a longer look.
    pace = _pace(points, day, 56 if lift else 28)
    if pace:
        result["per_week"] = round(pace[0] * 7, 2)
    if (target - current) * sign <= 0:
        result["on_pace"] = "reached"
    elif deadline and deadline <= day:
        result["on_pace"] = "no"
    elif deadline and pace:
        ahead = (deadline - day).days
        projected = current + pace[0] * ahead
        margin = 2 * pace[1] * ahead
        result["projected"] = round(projected, 1)
        result["projected_range"] = [round(projected - margin, 1), round(projected + margin, 1)]
        missing = (target - projected) * sign
        result["on_pace"] = "unclear" if abs(missing) < margin else "no" if missing > 0 else "yes"
    return result


COLUMNS = [
    "id",
    "name",
    "metric",
    "target_value",
    "deadline",
    "start",
    "current",
    "last_reading",
    "pct",
    "per_week",
    "projected",
    "projected_range",
    "on_pace",
]


def open_goals(conn: Connection, day: dt.date) -> list[dict[str, Any]]:
    """Goals that were open on `day`, with the progress of those that can be computed. Goals
    without a target or with a metric from before the list above have only nulls there."""
    goals = conn.execute(
        text(
            "SELECT id, name, metric, target_value, deadline, created_at::date AS created "
            "FROM goals WHERE created_at::date <= :day "
            "AND (status = 'open' OR closed_at::date > :day) "
            "ORDER BY deadline NULLS LAST, id"
        ),
        {"day": day},
    ).all()
    # The pace looks at most 56 days back, the start at most 28 before the goal.
    since = min([day, *(g.created for g in goals)]) - dt.timedelta(days=56)
    daily: Any = []
    if any(g.metric in DAILY_METRICS for g in goals):
        daily = conn.execute(
            text(
                f"SELECT local_date, {', '.join(DAILY_METRICS)} "  # noqa: S608
                "FROM daily_range(:s, :e) ORDER BY local_date"
            ),
            {"s": since, "e": day},
        ).all()

    result = []
    for g in goals:
        row = dict.fromkeys(COLUMNS) | {k: jsonable(v) for k, v in g._mapping.items()}
        del row["created"]
        points: Points = []
        if g.metric in DAILY_METRICS:
            points = [
                (d.local_date, float(d._mapping[g.metric]))
                for d in daily
                if d._mapping[g.metric] is not None
                # Today's steps are not all there yet.
                and not (g.metric == "steps" and d.local_date == today())
            ]
        elif g.metric.startswith(E1RM):
            sessions = conn.execute(
                text(
                    "SELECT local_date, e1rm_kg FROM v_exercise_e1rm WHERE exercise_id = :id "
                    "AND local_date BETWEEN :s AND :e ORDER BY local_date"
                ),
                {"id": g.metric.removeprefix(E1RM), "s": since, "e": day},
            ).all()
            points = [(s.local_date, float(s.e1rm_kg)) for s in sessions]
        if points and g.target_value is not None:
            row |= jsonable(
                evaluate(g.metric, points, float(g.target_value), g.created, g.deadline, day)
            )
        result.append(row)
    return result
