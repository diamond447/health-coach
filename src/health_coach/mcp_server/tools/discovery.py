"""Group 1: context and discovery."""

import datetime as dt
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from sqlalchemy import Connection, text

from health_coach import goals
from health_coach.analytics.tdee import WINDOW_DAYS, estimate_from_db
from health_coach.config import get_settings
from health_coach.db.engine import Role, get_engine
from health_coach.mcp_server import quality
from health_coach.mcp_server.common import DATA_NOTE, READ, add_tool, jsonable, rnd, tabular, today

# One-line descriptions for get_schema. Views carry their own COMMENT in the database.
TABLE_DOCS: dict[str, str] = {
    "daily_activity": "Per day: steps, distance, active and zone minutes, calories out, floors.",
    "daily_vitals": "Per day: resting HR, HRV (RMSSD), SpO2, breathing rate, skin temp delta.",
    "heart_rate_samples": "Intraday heart rate (ts, bpm). Large: always aggregate by time.",
    "sleep_sessions": "Sleep sessions; local_date is the wake-up date, is_main=false for naps.",
    "sleep_stages": "Stage intervals per sleep session (deep, light, rem, awake).",
    "exercise_sessions": "Workouts from the watch or logged by hand (BJJ, climbing, cycling...).",
    "body_metrics": "Weight, body fat, waist readings with source; several per day possible.",
    "foods": "Personal food library with macros per 100 g.",
    "nutrition_entries": "Eaten items with macros copied at logging time; meal and confidence.",
    "checkins": "Subjective daily check-in: energy, soreness, stress, motivation 1-5.",
    "exercises": "openGym exercise catalogue cache with primary/secondary muscles.",
    "strength_sessions": "Gym sessions mirrored from openGym.",
    "strength_sets": "Sets of each strength session: reps, weight_kg, rir, warm-up flag.",
    "targets": "Versioned nutrition targets; current = latest effective_from <= today.",
    "goals": "Goals such as 'bench 100 kg x 5' with deadline and status.",
    "coach_log": "Coach memory: decisions, observations, plans, reviews, notes, questions.",
    "tdee_estimates": "Nightly adaptive TDEE estimates with confidence.",
    "daily_scores": (
        "Recovery (0-100), day strain (0-21, cardio strain, muscular load) and "
        "sleep need/debt/performance."
    ),
    "journal_entries": "Daily tracked behaviours (alcohol, late caffeine, etc.) with amounts.",
    "app_settings": "Settings: sleep need baseline, alarm time, profile (hr_max, birth_year, sex).",
    "sync_state": "Last sync per source and data type, errors.",
}

EXAMPLES: dict[str, list[str]] = {
    "journal_entries": [
        "SELECT local_date, behavior, amount, note FROM journal_entries "
        "WHERE local_date >= current_date - 14 ORDER BY local_date DESC",
    ],
    "app_settings": [
        "SELECT key, value FROM app_settings ORDER BY key",
    ],
    "daily_scores": [
        "SELECT local_date, recovery, strain, sleep_performance FROM daily_scores "
        "ORDER BY local_date DESC LIMIT 7",
    ],
    "v_daily": [
        "SELECT local_date, kcal_in, protein_g, weight_kg, sleep_min, resting_hr "
        "FROM v_daily WHERE local_date >= current_date - 13 ORDER BY local_date",
        "SELECT * FROM daily_range(current_date - 6, current_date)",
    ],
    "targets": [
        "SELECT effective_from, phase, kcal, protein_g, weekly_rate_min_kg, weekly_rate_max_kg, "
        "reason FROM targets ORDER BY effective_from DESC, id DESC",
    ],
    "exercises": [
        "SELECT id, name, primary_muscles, equipment FROM exercises "
        "WHERE 'chest' = ANY(primary_muscles) AND 'barbell' = ANY(equipment) ORDER BY name",
    ],
    "v_weight_trend": [
        "SELECT local_date, trend_kg, weekly_rate_kg FROM v_weight_trend "
        "ORDER BY local_date DESC LIMIT 14",
    ],
    "heart_rate_samples": [
        "SELECT date_trunc('hour', ts) AS hour, "
        "round(avg(bpm)) AS avg_bpm, max(bpm) FROM heart_rate_samples "
        "WHERE ts >= now() - interval '1 day' GROUP BY 1 ORDER BY 1",
    ],
    "strength_sets": [
        "SELECT s.local_date, x.name, ss.set_no, ss.reps, ss.weight_kg, ss.rir "
        "FROM strength_sets ss JOIN strength_sessions s ON s.id = ss.session_id "
        "JOIN exercises x ON x.id = ss.exercise_id "
        "WHERE x.name ILIKE '%bench%' ORDER BY s.local_date DESC, ss.set_no LIMIT 50",
    ],
    "v_strength_set": [
        "SELECT v.local_date, x.name, round(sum(v.volume_kg)) AS volume_kg "
        "FROM v_strength_set v JOIN exercises x ON x.id = v.exercise_id "
        "WHERE NOT v.is_warmup GROUP BY 1, 2 ORDER BY 1 DESC LIMIT 50",
    ],
    "v_exercise_e1rm": [
        "SELECT local_date, e1rm_kg FROM v_exercise_e1rm WHERE exercise ILIKE '%squat%' "
        "ORDER BY local_date",
    ],
}

_COLUMNS_SQL = """
SELECT c.table_name, c.column_name, c.data_type, c.udt_name,
       col_description(format('%I.%I', c.table_schema, c.table_name)::regclass,
                       c.ordinal_position) AS comment
FROM information_schema.columns c
WHERE c.table_schema = 'public' AND c.table_name <> 'alembic_version'
ORDER BY c.table_name, c.ordinal_position
"""

_RELATIONS_SQL = """
SELECT c.relname AS name,
       CASE c.relkind WHEN 'v' THEN 'view' ELSE 'table' END AS kind,
       obj_description(c.oid, 'pg_class') AS comment
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v')
  AND has_table_privilege(c.oid, 'SELECT') AND c.relname <> 'alembic_version'
ORDER BY kind DESC, c.relname
"""


def _type(row: Any) -> str:
    if row.data_type == "ARRAY":
        return str(row.udt_name).lstrip("_") + "[]"
    if row.data_type == "USER-DEFINED":
        return f"enum {row.udt_name}"
    return str(row.data_type).replace("timestamp with time zone", "timestamptz")


def get_schema(
    table: Annotated[str | None, Field(description="Table or view name for full detail.")] = None,
) -> dict[str, Any]:
    """List readable tables and views, or show one in detail with example queries.

    Start with the v_* views; they join and clean the raw tables. local_date and
    CURRENT_DATE are days in the user's time zone.
    """
    with get_engine(Role.ro).connect() as conn:
        relations = {r.name: r for r in conn.execute(text(_RELATIONS_SQL)).all()}
        columns = conn.execute(text(_COLUMNS_SQL)).all()

    def describe(name: str) -> str:
        return relations[name].comment or TABLE_DOCS.get(name, "")

    table_name = table
    if table_name is None:
        cols_by_rel: dict[str, list[str]] = {}
        for c in columns:
            if c.table_name in relations:
                cols_by_rel.setdefault(c.table_name, []).append(c.column_name)
        return {
            "relations": [
                {
                    "name": name,
                    "kind": rel.kind,
                    "description": describe(name),
                    "columns": cols_by_rel.get(name, []),
                }
                for name, rel in relations.items()
            ],
            "hint": "Call get_schema(table=...) for types, column notes and example queries.",
        }

    if table_name not in relations:
        raise ToolError(f"unknown or unreadable relation {table_name!r}")
    return {
        "name": table_name,
        "kind": relations[table_name].kind,
        "description": describe(table_name),
        "columns": [
            {"name": c.column_name, "type": _type(c), **({"note": c.comment} if c.comment else {})}
            for c in columns
            if c.table_name == table_name
        ],
        "examples": EXAMPLES.get(table_name, []),
    }


_COVERAGE = {
    "activity": ("daily_activity", "local_date", ""),
    "vitals": ("daily_vitals", "local_date", ""),
    "heart_rate": ("heart_rate_samples", "", ""),  # see _heart_rate_coverage
    "sleep": ("sleep_sessions", "local_date", ""),
    "exercise": ("exercise_sessions", "local_date", "deleted_at IS NULL"),
    "weight": ("body_metrics", "local_date", "deleted_at IS NULL AND weight_kg IS NOT NULL"),
    "nutrition": ("nutrition_entries", "local_date", "deleted_at IS NULL"),
    "checkins": ("checkins", "local_date", ""),
    "strength": ("strength_sessions", "local_date", ""),
}


def _heart_rate_coverage(conn: Connection, since: dt.date) -> dict[str, Any]:
    """Coverage of the intraday samples (a million rows a year or more): first and last
    sample through the primary key, and only the last 30 days scanned for the day count,
    instead of converting every timestamp to a local date."""
    tz = get_settings().tz
    r = conn.execute(
        text(
            "SELECT (SELECT min(ts) FROM heart_rate_samples) AS first, "
            "       (SELECT max(ts) FROM heart_rate_samples) AS last, "
            "       (SELECT count(DISTINCT (ts AT TIME ZONE current_setting('TimeZone'))::date) "
            "        FROM heart_rate_samples WHERE ts >= :since_ts) AS days_30"
        ),
        {"since_ts": dt.datetime.combine(since, dt.time(), tz)},
    ).one()
    return {
        "data_type": "heart_rate",
        "first": r.first.astimezone(tz).date() if r.first else None,
        "last": r.last.astimezone(tz).date() if r.last else None,
        "days_30": r.days_30,
    }


def get_data_coverage() -> dict[str, Any]:
    """First and last date and days in the last 30 per data type, and the state of each sync:
    how much to trust an analysis.
    """
    since = today() - dt.timedelta(days=29)
    rows = []
    with get_engine(Role.ro).connect() as conn:
        for name, (tbl, day_expr, where) in _COVERAGE.items():
            if name == "heart_rate":
                rows.append(_heart_rate_coverage(conn, since))
                continue
            cond = f"WHERE {where}" if where else ""
            # Identifiers come from the constant above, never from input.
            r = conn.execute(
                text(
                    f"SELECT min({day_expr}) AS first, max({day_expr}) AS last, "  # noqa: S608
                    f"count(DISTINCT {day_expr}) FILTER (WHERE {day_expr} >= :since) AS days_30 "
                    f"FROM {tbl} {cond}"
                ),
                {"since": since},
            ).one()
            rows.append({"data_type": name, "first": r.first, "last": r.last, "days_30": r.days_30})
        sync = conn.execute(
            text(
                "SELECT source, data_type, last_success_at, last_error, error_count "
                "FROM sync_state WHERE data_type NOT LIKE '%backfill' ORDER BY source, data_type"
            )
        ).all()
        warnings = quality.sync_warnings(conn)
    return {
        "coverage": tabular(rows),
        "sync": tabular(sync),
        "warnings": warnings,
    }


SNAPSHOT_DAILY_COLUMNS = [
    "local_date",
    "kcal_in",
    "protein_g",
    "weight_kg",
    "steps",
    "sleep_min",
    "resting_hr",
    "hrv_rmssd_ms",
    "hard_sets",
    "exercise_min",
    "exercise_types",
    "energy",
    "soreness",
    "recovery",
    "strain",
]


def current_targets(conn: Any, day: dt.date) -> dict[str, Any] | None:
    row = conn.execute(
        text(
            "SELECT effective_from, phase, kcal, protein_g, protein_max_g, carbs_g, fat_g, steps, "
            "weekly_rate_min_kg, weekly_rate_max_kg, reason FROM targets "
            "WHERE effective_from <= :d ORDER BY effective_from DESC, id DESC LIMIT 1"
        ),
        {"d": day},
    ).first()
    return {k: jsonable(v) for k, v in row._mapping.items()} if row else None


def weight_status(conn: Any, targets: dict[str, Any] | None) -> dict[str, Any] | None:
    row = conn.execute(
        text(
            "SELECT local_date, weight_kg, avg_7d_kg, trend_kg, weekly_rate_kg "
            "FROM v_weight_trend ORDER BY local_date DESC LIMIT 1"
        )
    ).first()
    if row is None:
        return None
    status: dict[str, Any] = {
        "last_weigh_in": jsonable(row.local_date),
        "weight_kg": rnd(row.weight_kg, 0.1),
        "avg_7d_kg": rnd(row.avg_7d_kg, 0.1),
        "trend_kg": rnd(row.trend_kg, 0.1),
        "weekly_rate_kg": jsonable(row.weekly_rate_kg),
    }
    lo = targets.get("weekly_rate_min_kg") if targets else None
    hi = targets.get("weekly_rate_max_kg") if targets else None
    if row.weekly_rate_kg is not None and lo is not None and hi is not None:
        rate = float(row.weekly_rate_kg)
        status["rate_vs_target"] = "below" if rate < lo else "above" if rate > hi else "in band"
    return status


def get_context_snapshot() -> dict[str, Any]:
    """Start every conversation with this: phase and targets, the last 7 days, weight trend,
    TDEE, recovery, profile, recent coach log, open goals and data-quality warnings.

    Goals: pct is the way done from start (when the goal was set) to target_value, per_week
    the pace of the last 4 weeks (8 for a lift), projected where it leads by the deadline,
    on_pace whether that meets the target: yes, no, unclear (target within projected_range)
    or reached. Nulls: no usable data, target or deadline.

    recovery_today.points: how much each signal added to the recovery or took from it."""
    day = today()
    with get_engine(Role.ro).connect() as conn:
        targets = current_targets(conn, day)
        daily = conn.execute(
            text(
                f"SELECT {', '.join(SNAPSHOT_DAILY_COLUMNS)} FROM daily_range(:s, :e) "  # noqa: S608
                "LEFT JOIN daily_scores USING (local_date) ORDER BY local_date"
            ),
            {"s": day - dt.timedelta(days=6), "e": day},
        ).all()
        # Not the stored one of last night: that has no margin, without which 2,040 reads as fact.
        tdee, _, _ = estimate_from_db(conn, day, WINDOW_DAYS)
        from health_coach.mcp_server.tools.analytics import get_recovery_snapshot
        from health_coach.mcp_server.tools.journal import scoring_settings

        recovery = get_recovery_snapshot(conn, day)
        score_row = conn.execute(
            text(
                "SELECT recovery, flags, strain, cardio_load, muscular_score, "
                "       strain_target_low, strain_target_high, "
                "       sleep_performance, sleep_need_min, sleep_debt_min "
                "FROM daily_scores WHERE local_date = :d"
            ),
            {"d": day},
        ).first()

        scores_today = None
        if score_row:
            from health_coach.analytics.scores import calculate_strain_from_load, recovery_zone

            scores_today = {
                "recovery": score_row.recovery,
                "recovery_zone": recovery_zone(score_row.recovery),
                "flags": score_row.flags,
                "strain": jsonable(score_row.strain),
                "cardio_strain": (
                    calculate_strain_from_load(float(score_row.cardio_load))
                    if score_row.cardio_load is not None
                    else None
                ),
                "muscular_score": score_row.muscular_score,
                "strain_target": (
                    [jsonable(score_row.strain_target_low), jsonable(score_row.strain_target_high)]
                    if score_row.strain_target_low is not None
                    else None
                ),
                "sleep_performance": score_row.sleep_performance,
                "sleep_need_min": score_row.sleep_need_min,
                "sleep_debt_min": score_row.sleep_debt_min,
            }

        log = conn.execute(
            text(
                "SELECT id, ts, kind, title, left(body, 300) AS body, tags FROM coach_log "
                "ORDER BY ts DESC LIMIT 5"
            )
        ).all()
        snapshot = {
            "today": day.isoformat(),
            "weekday": f"{day:%A}",
            "targets": targets,
            "weight": weight_status(conn, targets),
            "profile": scoring_settings(conn),
            "last_7_days": tabular(daily, SNAPSHOT_DAILY_COLUMNS),
            "tdee": {
                "window_days": WINDOW_DAYS,
                "tdee": rnd(tdee.tdee, 10),
                "margin": rnd(tdee.margin, 10),
                "avg_intake": rnd(tdee.avg_intake, 10),
                "confidence": tdee.confidence,
            }
            if tdee.tdee is not None
            else None,
            "recovery_today": recovery,
            "scores_today": scores_today,
            "coach_log_recent": tabular(log),
            "open_goals": tabular(goals.open_goals(conn, day), goals.COLUMNS),
            "as_of": quality.as_of(conn),
            "warnings": quality.all_warnings(conn),
            "note": DATA_NOTE,
        }
    if targets is None:
        snapshot["warnings"].append("no targets set yet: use set_targets")
    return snapshot


def register(server: MCPServer) -> None:
    add_tool(server, get_context_snapshot, READ)
    add_tool(server, get_schema, READ)
    add_tool(server, get_data_coverage, READ)
