"""Group 3 (first part): weekly summary, scores and healthspan."""

import datetime as dt
import re
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from sqlalchemy import Connection, text

from health_coach.db.engine import Role, get_engine
from health_coach.healthspan import quarter_change
from health_coach.mcp_server import quality
from health_coach.mcp_server.common import (
    READ,
    add_tool,
    date_range,
    jsonable,
    rnd,
    tabular,
    today,
)
from health_coach.mcp_server.tools.analytics import recovery_context
from health_coach.mcp_server.tools.discovery import current_targets

_ISO_WEEK = re.compile(r"^(\d{4})-W(\d{2})$")


def _week_bounds(iso_week: str | None) -> tuple[dt.date, dt.date, str]:
    if iso_week is None:
        last_monday = today() - dt.timedelta(days=today().weekday() + 7)
        start = last_monday
    else:
        m = _ISO_WEEK.match(iso_week)
        if not m:
            raise ToolError("iso_week must look like 2026-W41")
        start = dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    year, week, _ = start.isocalendar()
    return start, start + dt.timedelta(days=6), f"{year}-W{week:02d}"


_WEEK_AGG = """
SELECT count(*) FILTER (WHERE kcal_in IS NOT NULL) AS days_logged,
       round(avg(kcal_in) FILTER (WHERE local_date < CURRENT_DATE)) AS kcal_avg,
       round(avg(protein_g) FILTER (WHERE local_date < CURRENT_DATE)) AS protein_avg_g,
       round(avg(steps) FILTER (WHERE local_date < CURRENT_DATE)) AS steps_avg,
       round(avg(sleep_min)) AS sleep_avg_min,
       round(avg(resting_hr)) AS resting_hr_avg,
       round(avg(hrv_rmssd_ms), 1) AS hrv_avg_ms,
       sum(strength_sessions) AS strength_sessions,
       sum(hard_sets) AS hard_sets,
       sum(exercise_min) AS exercise_min,
       count(*) FILTER (WHERE kcal_in BETWEEN target_kcal * 0.9 AND target_kcal * 1.1)
           AS days_kcal_on_target,
       count(*) FILTER (WHERE protein_g >= target_protein_g) AS days_protein_on_target,
       round(avg(energy), 1) AS energy_avg,
       round(avg(soreness), 1) AS soreness_avg
FROM daily_range(:s, :e)
"""


def _week_stats(conn: Connection, start: dt.date, end: dt.date) -> dict[str, Any]:
    agg = dict(conn.execute(text(_WEEK_AGG), {"s": start, "e": end}).one()._mapping)
    # One pass over the view instead of one per value.
    trend = conn.execute(
        text(
            "SELECT (array_agg(trend_kg ORDER BY local_date DESC))[1] AS end_trend, "
            "       (array_agg(trend_kg ORDER BY local_date DESC) "
            "            FILTER (WHERE local_date < :s))[1] AS start_trend, "
            "       count(*) FILTER (WHERE local_date >= :s) AS weigh_ins "
            "FROM v_weight_trend WHERE local_date <= :e"
        ),
        {"s": start, "e": end},
    ).one()
    agg["weigh_ins"] = trend.weigh_ins
    agg["weight_change_kg"] = (
        rnd(trend.end_trend - trend.start_trend, 0.01)
        if trend.end_trend is not None and trend.start_trend is not None
        else None
    )
    agg["kcal_avg"] = rnd(agg["kcal_avg"], 10)
    return {k: jsonable(v) for k, v in agg.items()}


def get_weekly_summary(
    iso_week: Annotated[
        str | None, Field(description="Like 2026-W41; default last full week")
    ] = None,
) -> dict[str, Any]:
    """One ISO week against its targets and the week before: intake, weight change, sleep,
    resting HR, HRV, steps, hard sets per muscle, other sports, new e1RM records.
    """
    start, end, label = _week_bounds(iso_week)
    prev_start, prev_end = start - dt.timedelta(days=7), start - dt.timedelta(days=1)
    with get_engine(Role.ro).connect() as conn:
        week = _week_stats(conn, start, end)
        prev = _week_stats(conn, prev_start, prev_end)
        delta = {
            k: round(week[k] - prev[k], 2)
            for k in week
            if isinstance(week[k], int | float) and isinstance(prev[k], int | float)
        }
        muscles = conn.execute(
            text(
                "SELECT muscle, hard_sets FROM v_strength_volume_weekly "
                "WHERE week_start = :s ORDER BY hard_sets DESC"
            ),
            {"s": start},
        ).all()
        sports = conn.execute(
            text(
                "SELECT activity_type, count(*) AS sessions, sum(duration_min) AS minutes "
                "FROM v_exercise "
                "WHERE local_date BETWEEN :s AND :e GROUP BY 1 ORDER BY 3 DESC"
            ),
            {"s": start, "e": end},
        ).all()
        records = conn.execute(
            text(
                "SELECT w.exercise, w.local_date, w.weight_kg, w.reps, w.e1rm_kg, "
                "       prev.best AS previous_best_kg "
                "FROM v_exercise_e1rm w "
                "JOIN LATERAL (SELECT max(e1rm_kg) AS best FROM v_exercise_e1rm p "
                "              WHERE p.exercise_id = w.exercise_id AND p.local_date < :s) prev "
                "  ON true "
                "WHERE w.local_date BETWEEN :s AND :e AND w.e1rm_kg > prev.best "
                "ORDER BY w.e1rm_kg - prev.best DESC"
            ),
            {"s": start, "e": end},
        ).all()
        targets = current_targets(conn, end)
        warnings = quality.logging_warnings(conn, end)
    return {
        "iso_week": label,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "targets": targets,
        "week": week,
        "previous_week": prev,
        "delta": delta,
        "hard_sets_per_muscle": tabular(muscles),
        "other_sports": tabular(sports),
        "e1rm_records": tabular(records),
        "warnings": warnings,
    }


SCORE_COLUMNS = [
    "local_date",
    "recovery",
    "recovery_zone",
    "recovery_z",
    "flags",
    "strain",
    "cardio_strain",
    "muscular_score",
    "strain_target",
    "cardio_load",
    "muscular_load",
    "zone_minutes",
    "sleep_performance",
    "sleep_need_min",
    "sleep_actual_min",
    "sleep_debt_min",
    "sleep_efficiency",
    "sleep_consistency",
    "planned_bedtime",
    "planned_wake",
    "algo_version",
]
# Per-day breakdowns, several hundred bytes a row: only on request or for a single day.
SCORE_DETAIL_COLUMNS = ["recovery_components", "activities"]


def get_scores(
    start: dt.date | None = None,
    end: dt.date | None = None,
    detail: Annotated[
        bool | None,
        Field(
            description="Add recovery_components and activities per day "
            "(default: only when start = end)"
        ),
    ] = None,
) -> dict[str, Any]:
    """Recovery (0-100; green from 67, yellow from 34, red below), strain (0-21), muscular load
    (0-100) and sleep need, debt and performance (minutes), one row per day; default last 7 days.

    A single day (start = end) also has `context`: what stands out beside the score (the
    check-in is not part of it), 30-day baselines, check-in and recent training load.
    `acute_chronic_ratio` describes the load, it does not predict injuries.
    """
    s, e = date_range(start, end)
    if detail is None:
        detail = s == e
    from health_coach.analytics.scores import calculate_strain_from_load, recovery_zone

    with get_engine(Role.ro).connect() as conn:
        rows = conn.execute(
            text(
                "SELECT local_date, recovery, recovery_z, recovery_components, flags, "
                "       strain, cardio_load, muscular_load, muscular_score, "
                "       zone_minutes, activities, "
                "       strain_target_low, strain_target_high, sleep_need_min, "
                "       sleep_actual_min, sleep_debt_min, sleep_performance, "
                "       sleep_efficiency, sleep_consistency, planned_bedtime, "
                "       planned_wake, algo_version "
                "FROM daily_scores WHERE local_date BETWEEN :s AND :e "
                "ORDER BY local_date"
            ),
            {"s": s, "e": e},
        ).all()

        days: list[dict[str, Any]] = []
        for r in rows:
            day = dict(r._mapping)
            day["recovery_zone"] = recovery_zone(r.recovery)
            day["cardio_strain"] = (
                calculate_strain_from_load(float(r.cardio_load))
                if r.cardio_load is not None
                else None
            )
            day["strain_target"] = (
                [r.strain_target_low, r.strain_target_high]
                if r.strain_target_low is not None
                else None
            )
            days.append(day)

        columns = SCORE_COLUMNS + (SCORE_DETAIL_COLUMNS if detail else [])
        return {
            "start": s.isoformat(),
            "end": e.isoformat(),
            **tabular(days, columns),
            **({"context": recovery_context(conn, s)} if s == e else {}),
            "as_of": quality.as_of(conn),
            "warnings": quality.all_warnings(conn),
        }


def get_healthspan(
    weeks: Annotated[int, Field(ge=1, le=52, description="Weeks of history")] = 12,
) -> dict[str, Any]:
    """Estimated biological age by week with the factors of the latest one. An estimate from
    published studies: never present it as a medical measurement.

    `change` compares the latest week with the one 13 weeks earlier; with `clear` false it
    cannot be told from noise. A new habit shows at about half its size, because each week
    averages 26 weeks: do not say that it had no effect. The years of a factor with
    `counted_in` are part of that other factor.
    """
    with get_engine(Role.ro).connect() as conn:
        rows = conn.execute(
            text(
                "SELECT week_start, delta_years, factors, "
                "       factors_with_data, age, algo_version "
                "FROM healthspan_weekly WHERE factors_with_data > 0 "
                "ORDER BY week_start DESC LIMIT :w"
            ),
            {"w": weeks},
        ).all()

        formatted_rows: list[dict[str, Any]] = []
        for r in reversed(rows):
            age_val = r.age
            delta_val = float(r.delta_years) if r.delta_years is not None else None
            bio_age = (
                round(age_val + delta_val, 1)
                if age_val is not None and delta_val is not None
                else None
            )
            formatted_rows.append(
                {
                    "week_start": r.week_start.isoformat(),
                    "delta_years": jsonable(r.delta_years),
                    "age": r.age,
                    "biological_age": bio_age,
                    "factors": r.factors,
                    "factors_with_data": r.factors_with_data,
                    "algo_version": r.algo_version,
                }
            )

        latest = formatted_rows[-1] if formatted_rows else None

        return {
            "latest": latest,
            "change": quarter_change(conn, rows[0].week_start) if rows else None,
            "history": [
                {k: v for k, v in week.items() if k != "factors"} for week in formatted_rows
            ],
            "disclaimer": (
                "Estimated biological age is based on published epidemiological studies, "
                "not a medical measurement."
            ),
            "as_of": quality.as_of(conn),
            "warnings": quality.all_warnings(conn),
        }


def register(server: MCPServer) -> None:
    add_tool(server, get_weekly_summary, READ)
    add_tool(server, get_scores, READ)
    add_tool(server, get_healthspan, READ)
