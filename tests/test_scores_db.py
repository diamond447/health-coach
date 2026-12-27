"""Database tests for daily WHOOP-style scores computation, worker job, and MCP tools."""

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from mcp import Client
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from health_coach.db.engine import Role, get_engine
from health_coach.jobs.scheduler import scores_history
from health_coach.jobs.scores import compute_scores, refresh_scores
from health_coach.mcp_server.common import today
from health_coach.mcp_server.server import create_server
from tests.mcp_result import json_result

PRAGUE = ZoneInfo("Europe/Prague")
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def call(tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    async with Client(create_server()) as client:
        result = await client.call_tool(tool, args or {})
    return json_result(result)


def _seed_synthetic_data(conn: Any, day: dt.date) -> None:
    # 1. 30 trailing nights of vitals (D-30 to D-1)
    for i in range(30, 0, -1):
        d = day - dt.timedelta(days=i)
        conn.execute(
            text(
                "INSERT INTO daily_vitals (local_date, resting_hr, hrv_rmssd_ms, "
                "breathing_rate, skin_temp_delta, spo2_avg, source) VALUES "
                "(:d, :rhr, :hrv, :br, :temp, :spo2, 'google_health')"
            ),
            {
                "d": d,
                "rhr": 60 + (i % 3),
                "hrv": 50.0 + (i % 5),
                "br": 14.0,
                "temp": 0.0,
                "spo2": 98.0,
            },
        )
        # Main sleep sessions for debt history
        start = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(23, 0), PRAGUE)
        end = dt.datetime.combine(d, dt.time(7, 0), PRAGUE)
        conn.execute(
            text(
                "INSERT INTO sleep_sessions (external_id, local_date, start_ts, end_ts, "
                "duration_min, time_in_bed_min, efficiency, is_main, source) VALUES "
                "(:ext, :d, :start, :end, 460, 480, 95, true, 'google_health')"
            ),
            {"ext": f"sleep-{d}", "d": d, "start": start, "end": end},
        )

    # 2. Vitals for day D
    conn.execute(
        text(
            "INSERT INTO daily_vitals (local_date, resting_hr, hrv_rmssd_ms, "
            "breathing_rate, skin_temp_delta, spo2_avg, source) VALUES "
            "(:d, 58, 55.0, 14.0, 0.1, 98.0, 'google_health')"
        ),
        {"d": day},
    )

    # 3. Main sleep ending on day D
    start_d = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(23, 0), PRAGUE)
    end_d = dt.datetime.combine(day, dt.time(7, 0), PRAGUE)
    conn.execute(
        text(
            "INSERT INTO sleep_sessions (external_id, local_date, start_ts, end_ts, "
            "duration_min, time_in_bed_min, efficiency, is_main, source) VALUES "
            "(:ext, :d, :start, :end, 450, 480, 94, true, 'google_health')"
        ),
        {"ext": f"sleep-{day}", "d": day, "start": start_d, "end": end_d},
    )

    # 4. Exercise workout and HR samples on day D
    workout_start = dt.datetime.combine(day, dt.time(10, 0), PRAGUE)
    workout_end = dt.datetime.combine(day, dt.time(11, 0), PRAGUE)
    conn.execute(
        text(
            "INSERT INTO exercise_sessions (external_id, local_date, start_ts, end_ts, "
            "activity_type, duration_min, avg_hr, max_hr, source) VALUES "
            "('run-1', :d, :start, :end, 'running', 60, 145, 160, 'google_health')"
        ),
        {"d": day, "start": workout_start, "end": workout_end},
    )

    # 60 HR samples (1 per minute)
    for m in range(60):
        ts = workout_start + dt.timedelta(minutes=m)
        conn.execute(
            text(
                "INSERT INTO heart_rate_samples (ts, bpm, source) "
                "VALUES (:ts, 145, 'google_health')"
            ),
            {"ts": ts},
        )


async def test_compute_scores_and_mcp_tools(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        _seed_synthetic_data(conn, day)

    # Ingest role computes scores
    engine = get_engine(Role.ingest)
    compute_scores(engine, day)

    # Verify daily_scores row
    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(
            text("SELECT * FROM daily_scores WHERE local_date = :d"),
            {"d": day},
        ).one()

    assert row.local_date == day
    assert row.recovery is not None
    assert row.recovery >= 67  # good vitals -> green
    assert row.recovery_z is not None
    assert isinstance(row.recovery_components, list)
    assert row.strain is not None and row.strain > 0.0
    assert row.cardio_load is not None and row.cardio_load > 0.0
    assert row.muscular_score is None  # no strength session seeded yet
    assert row.zone_minutes is not None
    assert len(row.activities) == 1
    assert row.activities[0]["name"] == "running"
    assert row.sleep_need_min is not None
    assert row.sleep_actual_min == 450
    assert row.sleep_performance is not None
    assert row.planned_bedtime is not None
    assert row.planned_wake is not None
    assert row.algo_version == 3

    # Test MCP tool get_scores: one row per day, details for a single day
    scores_res = await call("get_scores", {"start": day.isoformat(), "end": day.isoformat()})
    assert len(scores_res["rows"]) == 1
    scored_day = dict(zip(scores_res["columns"], scores_res["rows"][0], strict=True))
    assert scored_day["local_date"] == day.isoformat()
    assert scored_day["recovery_zone"] == "green"
    assert scored_day["cardio_strain"] is not None and scored_day["cardio_strain"] > 0
    assert scored_day["muscular_score"] is None
    assert scored_day["sleep_need_min"] is not None
    assert scored_day["sleep_actual_min"] == 450
    assert isinstance(scored_day["recovery_components"], dict | list)
    assert "activities" in scored_day

    # A range leaves the per-day breakdowns out unless asked for
    week = {"start": (day - dt.timedelta(days=6)).isoformat(), "end": day.isoformat()}
    brief = await call("get_scores", week)
    assert "recovery_components" not in brief["columns"]
    assert "sleep_actual_min" in brief["columns"]
    full = await call("get_scores", {**week, "detail": True})
    assert full["columns"][-2:] == ["recovery_components", "activities"]
    assert len(full["rows"]) == len(brief["rows"]) == 1

    # Test get_context_snapshot includes scores_today with cardio_strain and muscular_score
    snap = await call("get_context_snapshot")
    assert "scores_today" in snap
    assert snap["scores_today"] is not None
    assert snap["scores_today"]["recovery"] == row.recovery
    assert snap["scores_today"]["recovery_zone"] == "green"
    assert snap["scores_today"]["strain"] == float(row.strain)
    assert snap["scores_today"]["cardio_strain"] == scored_day["cardio_strain"]
    assert snap["scores_today"]["muscular_score"] is None
    assert snap["scores_today"]["sleep_performance"] is not None


def test_refresh_scores_and_sync_state(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        _seed_synthetic_data(conn, day)

    engine = get_engine(Role.ingest)
    count = refresh_scores(engine, days_back=2)
    assert count >= 2

    with get_engine(Role.ro).connect() as conn:
        sync_row = conn.execute(
            text("SELECT * FROM sync_state WHERE source = 'worker' AND data_type = 'scores'")
        ).first()
        assert sync_row is not None
        assert sync_row.last_success_at is not None
        assert sync_row.error_count == 0


def test_daily_scores_role_grants(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO daily_scores (local_date, recovery, strain, algo_version) "
                "VALUES (:d, 70, 10.5, 1)"
            ),
            {"d": day},
        )

    # coach_ro can SELECT
    with get_engine(Role.ro).connect() as conn:
        score = conn.execute(
            text("SELECT recovery FROM daily_scores WHERE local_date = :d"), {"d": day}
        ).scalar_one()
        assert score == 70

    # coach_ro cannot INSERT
    with get_engine(Role.ro).connect() as conn, pytest.raises(DBAPIError):
        conn.execute(
            text(
                "INSERT INTO daily_scores (local_date, recovery, algo_version) "
                "VALUES ('2020-01-01', 50, 1)"
            )
        )

    # coach_rw can SELECT but cannot INSERT/UPDATE daily_scores (worker only)
    with get_engine(Role.rw).connect() as conn:
        assert (
            conn.execute(
                text("SELECT recovery FROM daily_scores WHERE local_date = :d"), {"d": day}
            ).scalar_one()
            == 70
        )
    with get_engine(Role.rw).connect() as conn, pytest.raises(DBAPIError, match="permission"):
        conn.execute(
            text(
                "INSERT INTO daily_scores (local_date, recovery, algo_version) "
                "VALUES ('2020-01-01', 50, 1)"
            )
        )

    # ingest can INSERT and UPDATE
    with get_engine(Role.ingest).begin() as conn:
        conn.execute(
            text("UPDATE daily_scores SET recovery = 80 WHERE local_date = :d"),
            {"d": day},
        )
    with get_engine(Role.ro).connect() as conn:
        assert (
            conn.execute(
                text("SELECT recovery FROM daily_scores WHERE local_date = :d"), {"d": day}
            ).scalar_one()
            == 80
        )


def test_compute_scores_missing_data_stores_nulls(owner: Engine) -> None:
    """Missing HR/strength data and missing sleep session must store NULLs, not rest/0 values."""
    day = dt.date(2026, 5, 10)
    engine = get_engine(Role.ingest)
    compute_scores(engine, day)

    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(
            text("SELECT * FROM daily_scores WHERE local_date = :d"),
            {"d": day},
        ).one()

    # Strain fields must be NULL (not 0.0 or empty containers)
    assert row.strain is None
    assert row.cardio_load is None
    assert row.muscular_load is None
    assert row.muscular_score is None
    assert row.zone_minutes is None
    assert row.activities is None

    # Sleep fields must be NULL when no main sleep, but sleep_need_min stays
    assert row.sleep_need_min is not None
    assert row.sleep_actual_min is None
    assert row.sleep_debt_min is None
    assert row.sleep_performance is None
    assert row.sleep_efficiency is None
    assert row.sleep_consistency is None

    # Recovery is None since both HRV and resting HR are missing
    assert row.recovery is None


def test_debt_of_steady_short_nights_does_not_feed_itself(owner: Engine) -> None:
    """14 nights of 460 min and one of 450 against a base of 480 leave a debt of 20 min."""
    t = today()
    with owner.begin() as conn:
        _seed_synthetic_data(conn, t)
    refresh_scores(get_engine(Role.ingest), days_back=28)

    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(
            text(
                "SELECT sleep_debt_min, sleep_need_min, planned_bedtime, planned_wake, inputs "
                "FROM daily_scores WHERE local_date = :d"
            ),
            {"d": t},
        ).one()
    assert row.sleep_debt_min == 20
    # Tonight's need counts last night in, so it is not the need of the night that ended.
    assert row.inputs["need_tonight_min"] != row.sleep_need_min
    in_bed = (row.planned_wake - row.planned_bedtime).total_seconds() / 60
    assert row.inputs["need_tonight_min"] == pytest.approx(in_bed * 0.95, abs=2)


def test_plan_survives_midnight(owner: Engine) -> None:
    """The reminder for a bedtime after midnight reads yesterday's row, which the first
    refresh of the new day computes again."""
    t = today()
    yesterday = t - dt.timedelta(days=1)
    with owner.begin() as conn:
        _seed_synthetic_data(conn, t)
    refresh_scores(get_engine(Role.ingest), days_back=2)

    with get_engine(Role.ro).connect() as conn:
        plans = {
            r.local_date: r
            for r in conn.execute(
                text("SELECT local_date, planned_bedtime, inputs FROM daily_scores")
            )
        }
    assert plans[yesterday].planned_bedtime.astimezone(PRAGUE).date() == yesterday
    assert plans[yesterday].inputs["need_tonight_min"] is not None
    assert plans[yesterday - dt.timedelta(days=1)].planned_bedtime is None


def test_nightly_run_reaches_late_edits_and_a_new_max_heart_rate(owner: Engine) -> None:
    """A fresh week next to three weeks of old strain would move the 7/28 load ratio."""
    day = today() - dt.timedelta(days=20)
    with owner.begin() as conn:
        _seed_synthetic_data(conn, day)
    engine = get_engine(Role.ingest)
    compute_scores(engine, day)

    def strain() -> float:
        with get_engine(Role.ro).connect() as conn:
            return float(
                conn.execute(
                    text("SELECT strain FROM daily_scores WHERE local_date = :d"), {"d": day}
                ).scalar_one()
            )

    before = strain()
    with owner.begin() as conn:
        conn.execute(text("INSERT INTO app_settings (key, value) VALUES ('hr_max', '165')"))
    scores_history()
    assert strain() > before


def test_gym_day_without_the_band_has_no_zone_minutes(owner: Engine) -> None:
    """Zeros would count as a measured day without movement in the healthspan."""
    day = dt.date(2026, 5, 10)
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO strength_sessions (external_id, local_date, source) "
                "VALUES ('gym', :d, 'opengym')"
            ),
            {"d": day},
        )
    compute_scores(get_engine(Role.ingest), day)
    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(text("SELECT strain, zone_minutes FROM daily_scores")).one()
    assert row.strain is not None and row.zone_minutes is None


def test_logged_workout_counts_on_a_day_without_the_watch(owner: Engine) -> None:
    day = dt.date(2027, 3, 10)
    start = dt.datetime.combine(day, dt.time(18, 0), PRAGUE)
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO exercise_sessions (external_id, local_date, start_ts, end_ts, "
                "activity_type, duration_min, avg_hr, source) VALUES "
                "('by-hand', :d, :start, :end, 'bjj', 60, 150, 'manual')"
            ),
            {"d": day, "start": start, "end": start + dt.timedelta(hours=1)},
        )
    compute_scores(get_engine(Role.ingest), day)
    with owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT strain, cardio_load, zone_minutes FROM daily_scores WHERE local_date = :d"
            ),
            {"d": day},
        ).one()
    assert row.cardio_load > 0 and row.strain > 0
    assert row.zone_minutes is None


def test_refresh_scores_uses_app_settings(owner: Engine) -> None:
    """refresh_scores reads sleep_need_base_min and alarm_time from app_settings."""
    t = today()
    engine = get_engine(Role.ingest)

    with get_engine(Role.rw).begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_settings (key, value) VALUES "
                "('sleep_need_base_min', '540'::jsonb), "
                "('alarm_time', '\"06:00\"'::jsonb) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            )
        )

    refresh_scores(engine, days_back=0)

    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(
            text("SELECT sleep_need_min, planned_wake FROM daily_scores WHERE local_date = :d"),
            {"d": t},
        ).one()

    # Base need should be 540
    assert row.sleep_need_min == 540
    # Planned wake should be tomorrow at 06:00
    assert row.planned_wake is not None
    wake_local = row.planned_wake.astimezone(PRAGUE)
    assert wake_local.time() == dt.time(6, 0)


async def test_compute_scores_uses_stored_profile(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        _seed_synthetic_data(conn, day)
        conn.execute(
            text(
                "INSERT INTO app_settings (key, value) VALUES "
                "('hr_max', '205'::jsonb), ('sex', '\"female\"'::jsonb)"
            )
        )

    compute_scores(get_engine(Role.ingest), day)

    with get_engine(Role.ro).connect() as conn:
        inputs = conn.execute(
            text("SELECT inputs FROM daily_scores WHERE local_date = :d"), {"d": day}
        ).scalar_one()
    assert inputs["hr_max"] == 205.0


def test_compute_scores_strength_session_stores_muscular_score(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        _seed_synthetic_data(conn, day)
        conn.execute(
            text(
                "INSERT INTO exercises (id, name, category, primary_muscles, equipment) "
                "VALUES ('bench-id', 'Barbell Bench Press', 'Chest', '{chest}', '{barbell}') "
                "ON CONFLICT (id) DO NOTHING"
            )
        )
        # Add a strength session and set for day D
        st_start = dt.datetime.combine(day, dt.time(14, 0), PRAGUE)
        st_end = dt.datetime.combine(day, dt.time(15, 0), PRAGUE)
        sess_id = conn.execute(
            text(
                "INSERT INTO strength_sessions (external_id, local_date, routine_name, "
                "start_ts, end_ts, source) VALUES "
                "('st-1', :d, 'Upper Body', :start, :end, 'fit') RETURNING id"
            ),
            {"d": day, "start": st_start, "end": st_end},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO strength_sets (session_id, external_id, exercise_id, set_no, reps, "
                "weight_kg, rpe, is_warmup) VALUES "
                "(:sid, 'st-set-1', 'bench-id', 1, 10, 100, 8.0, false)"
            ),
            {"sid": sess_id},
        )

    compute_scores(get_engine(Role.ingest), day)

    with get_engine(Role.ro).connect() as conn:
        row = conn.execute(
            text("SELECT muscular_score, activities FROM daily_scores WHERE local_date = :d"),
            {"d": day},
        ).one()

    assert row.muscular_score is not None
    assert row.muscular_score > 0
    st_act = next(a for a in row.activities if a["kind"] == "strength")
    assert st_act["score"] is not None
    assert st_act["score"] > 0
