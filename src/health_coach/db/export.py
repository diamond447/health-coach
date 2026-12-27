"""Export of the owner's own data as CSV files, one per table (`health-coach export DIR`)."""

from pathlib import Path

from sqlalchemy import text

from health_coach.db.engine import Role, get_engine

# Without raw payloads, tokens and intraday samples: those are for a database backup.
# Entries the owner deleted stay out.
EXPORTS = {
    "daily": "SELECT * FROM v_daily ORDER BY local_date",
    "scores": "SELECT * FROM daily_scores ORDER BY local_date",
    "nutrition": """
        SELECT ts, local_date, meal, description, grams, kcal, protein_g, carbs_g, fat_g, fiber_g,
               micros, confidence, source
        FROM nutrition_entries WHERE deleted_at IS NULL ORDER BY ts, id""",
    "body": """
        SELECT ts, local_date, weight_kg, body_fat_pct, waist_cm, source
        FROM body_metrics WHERE deleted_at IS NULL ORDER BY ts, id""",
    "sleep": """
        SELECT local_date, start_ts, end_ts, duration_min, time_in_bed_min, efficiency,
               minutes_deep, minutes_light, minutes_rem, minutes_awake, sleep_score, is_main, source
        FROM sleep_sessions ORDER BY start_ts, id""",
    "activities": """
        SELECT * FROM exercise_sessions WHERE deleted_at IS NULL ORDER BY start_ts, id""",
    "sets": """
        SELECT s.local_date, s.start_ts, s.routine_name, s.day_name, e.name AS exercise, ss.set_no,
               ss.reps, ss.side_reps, ss.weight_kg, ss.rir, ss.rpe, ss.is_warmup, ss.source
        FROM strength_sets ss
        JOIN strength_sessions s ON s.id = ss.session_id
        JOIN exercises e ON e.id = ss.exercise_id
        ORDER BY s.local_date, s.id, ss.id""",
    "checkins": """
        SELECT local_date, energy, soreness, stress, motivation, notes, source
        FROM checkins ORDER BY local_date""",
    "journal": """
        SELECT local_date, behavior, amount, note, source
        FROM journal_entries WHERE deleted_at IS NULL ORDER BY local_date, id""",
    "coach_log": """
        SELECT ts, kind, title, body, tags, related_from, related_to, source
        FROM coach_log ORDER BY ts, id""",
}


def export_csv(directory: Path) -> dict[str, int]:
    """Write the files into DIRECTORY. Returns the number of rows per file."""
    directory.mkdir(parents=True, exist_ok=True)
    rows = {}
    with get_engine(Role.ro).begin() as conn:
        conn.execute(text("SET LOCAL statement_timeout = 0"))  # 5 s is for the coach's queries
        raw = conn.connection.driver_connection
        assert raw is not None
        for name, query in EXPORTS.items():
            with (directory / f"{name}.csv").open("wb") as file, raw.cursor() as cur:
                with cur.copy(f"COPY ({query}) TO STDOUT (FORMAT csv, HEADER)") as copy:
                    for chunk in copy:
                        file.write(chunk)
                rows[name] = cur.rowcount
    return rows
