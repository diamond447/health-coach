"""Tests for the healthstats web backend (Starlette API and static/SPA serving)."""

import datetime as dt
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text
from starlette.testclient import TestClient

from health_coach.config import Settings
from health_coach.db.engine import Role, get_engine
from health_coach.mcp_server.common import today
from health_coach.web.queries.recovery import _red_sentence, _vitals_sentence
from health_coach.web.server import create_app
from tests.conftest import _role_url

PRAGUE = ZoneInfo("Europe/Prague")


def _seed_test_data(conn: Any, day: dt.date) -> None:
    if conn.execute(text("SELECT 1 FROM daily_scores WHERE local_date = :d"), {"d": day}).scalar():
        return
    # 1. 30 trailing nights of vitals (D-30 to D)
    for i in range(30, -1, -1):
        d = day - dt.timedelta(days=i)
        conn.execute(
            text(
                "INSERT INTO daily_vitals (local_date, resting_hr, hrv_rmssd_ms, "
                "breathing_rate, skin_temp_delta, spo2_avg, source) VALUES "
                "(:d, :rhr, :hrv, :br, :temp, :spo2, 'google_health') "
                "ON CONFLICT (local_date) DO NOTHING"
            ),
            {
                "d": d,
                "rhr": 55 + (i % 3),
                "hrv": 52.0 + (i % 5),
                "br": 14.1,
                "temp": 0.2,
                "spo2": 96.0,
            },
        )
        conn.execute(
            text(
                "INSERT INTO daily_activity (local_date, steps, active_zone_minutes, "
                "calories_out, source) VALUES "
                "(:d, :steps, :act, :cal, 'google_health') "
                "ON CONFLICT (local_date) DO NOTHING"
            ),
            {
                "d": d,
                "steps": 8432 + i * 10,
                "act": 46,
                "cal": 2640,
            },
        )
        # Sleep session
        start_ts = dt.datetime.combine(d - dt.timedelta(days=1), dt.time(23, 18), PRAGUE)
        end_ts = dt.datetime.combine(d, dt.time(6, 52), PRAGUE)
        sess_id = conn.execute(
            text(
                "INSERT INTO sleep_sessions (external_id, local_date, start_ts, end_ts, "
                "duration_min, time_in_bed_min, efficiency, is_main, source) VALUES "
                "(:ext, :d, :st, :et, 432, 454, 95, true, 'google_health') "
                "RETURNING id"
            ),
            {
                "ext": f"sleep-{d.isoformat()}",
                "d": d,
                "st": start_ts,
                "et": end_ts,
            },
        ).scalar_one()

        # Stages for day D only
        if i == 0:
            stages = [
                ("light", start_ts, start_ts + dt.timedelta(minutes=30)),
                ("deep", start_ts + dt.timedelta(minutes=30), start_ts + dt.timedelta(minutes=90)),
                (
                    "rem",
                    start_ts + dt.timedelta(minutes=90),
                    start_ts + dt.timedelta(minutes=150),
                ),
                (
                    "awake",
                    start_ts + dt.timedelta(minutes=150),
                    start_ts + dt.timedelta(minutes=160),
                ),
                ("light", start_ts + dt.timedelta(minutes=160), end_ts),
            ]
            for stg, s_t, e_t in stages:
                conn.execute(
                    text(
                        "INSERT INTO sleep_stages (session_id, stage, start_ts, end_ts) "
                        "VALUES (:sid, :stg, :st, :et)"
                    ),
                    {"sid": sess_id, "stg": stg, "st": s_t, "et": e_t},
                )

        # Daily scores
        inputs_data = {
            "rest_hr": 52.0,
            "hr_max": 190.0,
            "need_tonight_min": 505,
            "baselines": {
                "hrv": [3.95, 0.12],  # center, scale (exp(3.95) ~ 52)
                "rhr": [54.0, 2.5],
                "breathing_rate": [14.0, 0.5],
                "skin_temp": [0.0, 0.2],
            },
        }
        conn.execute(
            text(
                "INSERT INTO daily_scores (local_date, recovery, recovery_z, "
                "recovery_components, flags, strain, cardio_load, muscular_load, "
                "muscular_score, zone_minutes, activities, strain_target_low, "
                "strain_target_high, sleep_need_min, sleep_actual_min, "
                "sleep_debt_min, sleep_performance, sleep_efficiency, "
                "sleep_consistency, planned_bedtime, planned_wake, inputs, "
                "algo_version, source) VALUES "
                "(:d, :rec, 0.8, :comp, :flags, :strain, 74.0, 18.0, :muscular_score, "
                ":zones, :acts, 12.0, 15.0, 491, 432, 14, 88, 95, 81, :bed, :wake, "
                ":inp, 3, 'worker') "
                "ON CONFLICT (local_date) DO NOTHING"
            ),
            {
                "d": d,
                "rec": 74 if i == 0 else 60 + (i % 20),
                "muscular_score": 64 if i == 0 or (i % 3 == 0) else None,
                "comp": json.dumps(
                    [
                        {"signal": "hrv", "value": 62.0, "z": 1.1, "weight": 0.5, "points": 9},
                        {
                            "signal": "resting_hr",
                            "value": 52.0,
                            "z": 0.9,
                            "weight": 0.2,
                            "points": 4,
                        },
                    ]
                ),
                "flags": ["illness"] if i == 5 else [],
                "strain": 11.8 if i == 0 else 10.5,
                "zones": json.dumps({"Z1": 48, "Z2": 26, "Z3": 18, "Z4": 9, "Z5": 2}),
                "acts": json.dumps(
                    [
                        {
                            "kind": "strength",
                            "name": "Push",
                            "start": dt.datetime.combine(d, dt.time(7, 10), PRAGUE).isoformat(),
                            "end": dt.datetime.combine(d, dt.time(8, 12), PRAGUE).isoformat(),
                            "avg_hr": 118,
                            "max_hr": 152,
                            "load": 40.0,
                            "strain": 6.1,
                            "score": 64.0,
                        }
                    ]
                ),
                "bed": dt.datetime.combine(d, dt.time(22, 0), PRAGUE),
                "wake": dt.datetime.combine(d + dt.timedelta(days=1), dt.time(6, 30), PRAGUE),
                "inp": json.dumps(inputs_data),
            },
        )

    # 2. Nutrition and targets
    conn.execute(
        text(
            "INSERT INTO targets (effective_from, phase, kcal, protein_g, carbs_g, fat_g, "
            "steps, weekly_rate_min_kg, weekly_rate_max_kg, reason, source) VALUES "
            "(:ef, 'cut', 2400, 160, 260, 75, 10000, -0.5, -0.3, 'Start cut', 'coach')"
        ),
        {"ef": day - dt.timedelta(days=60)},
    )
    for i in range(14, -1, -1):
        d = day - dt.timedelta(days=i)
        conn.execute(
            text(
                "INSERT INTO nutrition_entries (local_date, meal, description, grams, "
                "kcal, protein_g, carbs_g, fat_g, fiber_g, ts, confidence, source, micros) VALUES "
                "(:d, 'breakfast', 'Ovesná kaše', 100, 520, 24.0, 70.0, 12.0, "
                " 8.0, :ts, 'exact', 'manual', CAST(:micros_bf AS jsonb)), "
                "(:d, 'lunch', 'Kuřecí rizoto', 350, 760, 42.0, 85.0, 18.0, "
                " 5.0, :ts, 'exact', 'manual', CAST(:micros_lu AS jsonb)) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "d": d,
                "ts": dt.datetime.combine(d, dt.time(8, 0), PRAGUE),
                "micros_bf": json.dumps(
                    {
                        "magnesium": 0.06,
                        "iron": 0.002,
                        "thiamin": 0.0003,
                        "sugar": 4.0,
                    }
                ),
                "micros_lu": json.dumps(
                    {
                        "sodium": 0.75,
                        "potassium": 0.6,
                        "calcium": 0.15,
                        "zinc": 0.003,
                        "vitamin_c": 0.025,
                        "vitamin_b12": 0.0000018,
                        "saturated_fat": 3.8,
                    }
                ),
            },
        )

    # 3. Heart rate samples for intraday chart
    day_start = dt.datetime.combine(day, dt.time(0, 0), PRAGUE)
    for m in range(0, 24 * 60, 15):
        s_ts = day_start + dt.timedelta(minutes=m)
        conn.execute(
            text("INSERT INTO heart_rate_samples (ts, bpm) VALUES (:ts, :bpm)"),
            {"ts": s_ts, "bpm": 60 + (m % 40)},
        )

    # 4. Body metrics for weight trend
    for i in range(30, -1, -1):
        d = day - dt.timedelta(days=i)
        conn.execute(
            text(
                "INSERT INTO body_metrics (local_date, ts, weight_kg, source) VALUES "
                "(:d, :ts, :w, 'scale') ON CONFLICT DO NOTHING"
            ),
            {"d": d, "ts": dt.datetime.combine(d, dt.time(7, 0), PRAGUE), "w": 82.0 - i * 0.04},
        )

    # 5. Exercises & Strength sessions
    conn.execute(
        text(
            "INSERT INTO exercises (id, name, primary_muscles, secondary_muscles, source) VALUES "
            "('bench_press', 'Bench Press', '{chest}', '{triceps,shoulders}', 'catalogue'), "
            "('squat', 'Squat', '{quads}', '{glutes}', 'catalogue') "
            "ON CONFLICT (id) DO NOTHING"
        )
    )
    st_id = conn.execute(
        text(
            "INSERT INTO strength_sessions "
            "(external_id, routine_name, local_date, start_ts, end_ts, source) VALUES "
            "('ext-push-1', 'Push', :d, :st, :et, 'opengym') RETURNING id"
        ),
        {
            "d": day,
            "st": dt.datetime.combine(day, dt.time(7, 10), PRAGUE),
            "et": dt.datetime.combine(day, dt.time(8, 12), PRAGUE),
        },
    ).scalar_one()

    conn.execute(
        text(
            "INSERT INTO strength_sets ("
            "  session_id, external_id, exercise_id, set_no, weight_kg, reps, rir, is_warmup"
            ") VALUES "
            "(:sid, 'set-1', 'bench_press', 1, 80.0, 10, 2, false), "
            "(:sid, 'set-2', 'bench_press', 2, 85.0, 8, 1, false)"
        ),
        {"sid": st_id},
    )

    conn.execute(
        text(
            "INSERT INTO exercise_sessions (external_id, local_date, start_ts, end_ts, "
            "activity_type, duration_min, avg_hr, max_hr, calories, distance_km, source) "
            "VALUES ('run-1', :d, :st, :et, 'run', 32, 148, 171, 380, 5.2, 'google_health')"
        ),
        {
            "d": day,
            "st": dt.datetime.combine(day, dt.time(17, 30), PRAGUE),
            "et": dt.datetime.combine(day, dt.time(18, 2), PRAGUE),
        },
    )

    # 6. Journal entries: alcohol and late meals on alternate days (enough for
    # insights), sauna only yesterday
    conn.execute(
        text(
            "INSERT INTO journal_entries (local_date, behavior, amount, note, source) VALUES "
            "(:yd, 'sauna', 1, 'sauna večer', 'chat') "
            "ON CONFLICT DO NOTHING"
        ),
        {"yd": day - dt.timedelta(days=1)},
    )
    for i in range(1, 13):
        conn.execute(
            text(
                "INSERT INTO journal_entries (local_date, behavior, amount, note, source) "
                "VALUES (:d, :b, NULL, NULL, 'chat') ON CONFLICT DO NOTHING"
            ),
            {"d": day - dt.timedelta(days=i), "b": "alcohol" if i % 2 else "late_meal"},
        )

    # 7. Coach log
    conn.execute(
        text(
            "INSERT INTO coach_log (ts, kind, title, body, source) VALUES "
            "(:ts, 'review', 'Týdenní review', 'Super týden, tréninky splněny.', 'coach')"
        ),
        {"ts": dt.datetime.combine(day, dt.time(8, 0), PRAGUE)},
    )

    # Goals: one with progress, one from before the metrics were a fixed list
    conn.execute(
        text(
            "INSERT INTO goals (name, metric, target_value, deadline, created_at, source) VALUES "
            "('Váha 84 kg', 'weight_kg', 84, :deadline, :ts, 'chat'), "
            "('Dřep 140 kg', 'e1rm_kg', 140, NULL, :ts, 'chat')"
        ),
        {
            "deadline": day + dt.timedelta(days=60),
            "ts": dt.datetime.combine(day - dt.timedelta(days=21), dt.time(8, 0), PRAGUE),
        },
    )


def test_web_endpoints(migrated_db: str, owner: Engine) -> None:
    """Verify all API endpoints with synthetic data in migrated_db."""
    today_d = dt.date(2026, 10, 25)
    with get_engine(Role.owner).connect() as conn:
        _seed_test_data(conn, today_d)
        conn.commit()

    settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        timezone="Europe/Prague",
        web_allowed_users=[],  # No auth check in dev mode
    )
    app = create_app(settings)
    client = TestClient(app)

    # 1. /healthz
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    # 2. /api/day
    res = client.get(f"/api/day?date={today_d.isoformat()}")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    data = res.json()
    assert data["date"] == "2026-10-25"
    assert data["scores"]["recovery"] == 74
    assert data["scores"]["recovery_zone"] == "green"
    assert data["scores"]["strain"] == 11.8
    assert data["scores"]["cardio_strain"] is not None
    assert data["scores"]["muscular_score"] == 64
    assert data["vitals"]["resting_hr"] is not None
    assert data["activity"]["steps"] is not None
    assert "as_of" in data
    assert any(a.get("score") == 64.0 for a in data.get("activities", []))

    # 3. /api/recovery
    res = client.get(f"/api/recovery?date={today_d.isoformat()}&days=30")
    assert res.status_code == 200
    data = res.json()
    assert data["recovery"] == 74
    assert data["zone"] == "green"
    assert len(data["hrv_series"]) == 30
    assert len(data["rhr_series"]) == 30
    assert len(data["sleep_series"]) == 30
    assert len(data["breathing_series"]) == 30
    assert len(data["skin_temp_series"]) == 30
    assert data["hrv_band"] is not None
    assert data["breathing_series"][0]["band_lo"] is not None
    assert data["skin_temp_series"][0]["band_lo"] is not None
    assert data["sleep_series"][0]["band_lo"] is None

    # 4. /api/sleep
    res = client.get(f"/api/sleep?date={today_d.isoformat()}")
    assert res.status_code == 200
    data = res.json()
    assert data["session"]["efficiency"] == 95
    assert len(data["stages"]) > 0
    assert len(data["week"]) == 30
    assert data["need_breakdown"]["base_need_min"] is not None
    assert "tonight_plan" in data

    # 5. /api/strain
    res = client.get(f"/api/strain?date={today_d.isoformat()}")
    assert res.status_code == 200
    data = res.json()
    assert data["strain"] == 11.8
    assert data["cardio_strain"] is not None
    assert data["muscular_score"] == 64
    assert len(data["zones"]) == 5
    assert len(data["hr_points"]) > 0
    assert len(data["week_strains"]) == 30
    assert "cardio_strain" in data["week_strains"][0]
    assert "muscular_score" in data["week_strains"][0]
    assert any(a.get("score") == 64.0 for a in data.get("activities", []))

    # 6. /api/nutrition
    res = client.get(f"/api/nutrition?date={today_d.isoformat()}")
    assert res.status_code == 200
    data = res.json()
    assert data["target_kcal"] == 2400
    assert len(data["macros"]) == 4
    assert len(data["meals"]) > 0
    assert "energy_balance" in data
    assert "tdee_margin" in data["energy_balance"]
    assert len(data["micros"]) > 0
    assert data["micros_coverage"]["entries_with"] == 2
    assert data["micros_coverage"]["entries_total"] == 2

    # 7. /api/trends
    res = client.get(f"/api/trends?date={today_d.isoformat()}&days=30")
    assert res.status_code == 200
    data = res.json()
    assert data["days"] == 30
    assert "recovery" in data
    assert "hrv" in data
    assert "rhr" in data
    assert "sleep" in data
    assert "strain" in data
    assert "cardio_series" in data["strain"]
    assert "muscular_series" in data["strain"]
    assert data["strain"]["cardio_avg"] is not None
    assert "weight" in data
    assert "kcal" in data

    # 8. /api/calendar
    res = client.get("/api/calendar?month=2026-10")
    assert res.status_code == 200
    data = res.json()
    assert data["month"] == "2026-10"
    assert len(data["cells"]) >= 31
    assert data["stats"]["avg_recovery"] is not None

    # 9. /api/journal: yesterday's evening by default, any other day of the edit window
    # on request, with the same insights
    res = client.get(f"/api/journal?date={today_d.isoformat()}&days=60")
    assert res.status_code == 200
    data = res.json()
    assert data["log_date"] == "2026-10-24"
    assert data["min_log_date"] == "2026-10-11"
    assert data["max_log_date"] == "2026-10-25"
    assert {e["behavior"] for e in data["entries"]} == {"sauna", "alcohol"}

    res = client.get(f"/api/journal?date={today_d.isoformat()}&days=60&log_date=2026-10-22")
    assert res.status_code == 200
    other = res.json()
    assert other["log_date"] == "2026-10-22"
    assert [e["behavior"] for e in other["entries"]] == ["alcohol"]
    assert other["insights"] == data["insights"]

    for log_date, status in [
        ("2026-10-25", 200),
        ("2026-10-11", 200),
        ("2026-10-26", 400),
        ("2026-10-10", 400),
    ]:
        res = client.get(f"/api/journal?date={today_d.isoformat()}&log_date={log_date}")
        assert res.status_code == status, log_date

    # 10. /api/report
    res = client.get(f"/api/report?period=week&end={today_d.isoformat()}")
    assert res.status_code == 200
    data = res.json()
    assert "tiles" in data
    assert "daily_recovery" in data
    assert data["coach_review"] is not None
    assert data["tiles"]["strain"]["cardio_avg"] is not None
    assert "muscular_avg" in data["tiles"]["strain"]

    # 11. /api/activity
    res = client.get(f"/api/activity?date={today_d.isoformat()}&days=30")
    assert res.status_code == 200
    data = res.json()
    assert data["date"] == "2026-10-25"
    assert data["days"] == 30
    assert data["steps"]["target"] == 10000
    assert data["steps"]["avg"] is not None
    assert len(data["steps"]["series"]) == 30
    assert data["active_minutes"]["avg"] is not None
    assert len(data["active_minutes"]["series"]) == 30
    assert data["calories_out"]["avg"] is not None
    assert len(data["calories_out"]["series"]) == 30

    # 12. /api/night
    res = client.get(f"/api/night?date={today_d.isoformat()}&days=30")
    assert res.status_code == 200
    data = res.json()
    assert data["date"] == "2026-10-25"
    assert data["days"] == 30
    assert data["hrv"]["current"] is not None
    assert data["hrv"]["avg"] is not None
    assert data["hrv"]["band"] is not None
    assert len(data["hrv"]["series"]) == 30
    assert data["rhr"]["band"] is not None
    assert data["breathing"]["band"] is not None
    assert data["skin_temp"]["band"] is not None
    assert data["spo2"]["band"] is None
    assert len(data["spo2"]["series"]) == 30


def test_web_auth_and_public_routes(migrated_db: str, owner: Engine) -> None:
    """Test header check: 403 on disallowed, 200 on allowed, public path bypass, SPA fallback."""
    settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        web_allowed_users=["valid_user"],
        web_user_header="X-authentik-username",
    )
    app = create_app(settings)
    client = TestClient(app)

    # 1. API route without header -> 403 JSON
    res = client.get("/api/day")
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"
    assert res.headers["cache-control"] == "no-store"

    # 2. API route with wrong user -> 403 JSON
    res = client.get("/api/day", headers={"X-authentik-username": "intruder"})
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # 3. API route with allowed user -> 200
    res = client.get("/api/day", headers={"X-authentik-username": "valid_user"})
    assert res.status_code == 200

    # 4. Public path /healthz bypasses auth without header
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    # 5. SPA fallback route without header returns 200 HTML
    res = client.get("/recovery")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert res.headers["cache-control"] == "no-cache"

    res = client.get("/spanek")
    assert res.status_code == 200

    res = client.get("/aktivita")
    assert res.status_code == 200

    res = client.get("/noc")
    assert res.status_code == 200

    # 6. Path traversal attempt falls back to SPA index.html and cannot escape STATIC_DIR
    res = client.get("/../../../etc/passwd")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]


def test_web_security_headers() -> None:
    """Every response, including auth rejections, forbids framing and MIME sniffing."""
    client = TestClient(create_app(Settings(web_allowed_users=["valid_user"])))
    for path, status in (("/healthz", 200), ("/recovery", 200), ("/api/day", 403)):
        res = client.get(path)
        assert res.status_code == status
        csp = res.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in csp
        assert "script-src 'self';" in csp
        assert res.headers["x-frame-options"] == "DENY"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["referrer-policy"] == "same-origin"


def test_web_compresses_larger_responses(migrated_db: str, owner: Engine) -> None:
    today_d = dt.date(2026, 10, 25)
    with get_engine(Role.owner).connect() as conn:
        _seed_test_data(conn, today_d)
        conn.commit()
    client = TestClient(create_app(Settings(timezone="Europe/Prague")))
    gz = {"accept-encoding": "gzip"}
    res = client.get("/api/trends?days=90", headers=gz)
    assert res.status_code == 200
    assert res.headers["content-encoding"] == "gzip"
    assert res.headers["vary"] == "Accept-Encoding"
    assert res.num_bytes_downloaded < len(res.content)
    assert res.headers["x-content-type-options"] == "nosniff"  # headers survive
    assert res.json()  # TestClient decodes it like a browser
    # Small responses and clients without gzip get the plain body
    assert "content-encoding" not in client.get("/healthz", headers=gz).headers
    plain = client.get("/api/trends?days=90", headers={"accept-encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.content == res.content


def test_web_input_validation(migrated_db: str, owner: Engine) -> None:
    """Test 400 JSON errors for malformed date, month, period, and days clamping/validation."""
    today_d = dt.date(2026, 10, 25)
    with get_engine(Role.owner).connect() as conn:
        _seed_test_data(conn, today_d)
        conn.commit()

    settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        timezone="Europe/Prague",
        web_allowed_users=[],
    )
    app = create_app(settings)
    client = TestClient(app)

    # 1. Malformed date -> 400 {"error": "bad_request", ...}
    for endpoint in [
        "/api/day?date=invalid",
        "/api/day?date=2026-02-31",
        "/api/recovery?date=not-a-date",
        "/api/sleep?date=bad",
        "/api/strain?date=2026-99-99",
        "/api/nutrition?date=bad-date",
        "/api/trends?date=bad",
        "/api/journal?date=bad",
        "/api/journal?log_date=bad",
        "/api/report?end=bad",
        "/api/activity?date=bad",
        "/api/night?date=bad",
    ]:
        res = client.get(endpoint)
        assert res.status_code == 400, f"Expected 400 for {endpoint}, got {res.status_code}"
        assert res.json()["error"] == "bad_request"
        assert "detail" in res.json()

    # 2. Malformed month -> 400 {"error": "bad_request", ...}
    for bad_month in ["bad", "2026-13", "2026", "2026-00", "2026-1-1"]:
        res = client.get(f"/api/calendar?month={bad_month}")
        assert res.status_code == 400
        assert res.json()["error"] == "bad_request"

    # 3. Malformed period -> 400 {"error": "bad_request", ...}
    for bad_period in ["year", "day", "all", "123"]:
        res = client.get(f"/api/report?period={bad_period}")
        assert res.status_code == 400
        assert res.json()["error"] == "bad_request"

    # 4. Trends days validation: only 7, 30, 90 allowed, else 400
    for bad_days in ["14", "60", "1", "365", "abc", "-7"]:
        res = client.get(f"/api/trends?days={bad_days}")
        assert res.status_code == 400
        assert res.json()["error"] == "bad_request"

    for valid_days in [7, 30, 90]:
        res = client.get(f"/api/trends?days={valid_days}")
        assert res.status_code == 200
        assert res.json()["days"] == valid_days

    # 5. Clamping days to 7..365 on recovery and journal
    res = client.get("/api/recovery?days=1")
    assert res.status_code == 200
    assert len(res.json()["hrv_series"]) == 7  # clamped to 7

    res = client.get("/api/recovery?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    res = client.get("/api/journal?days=1")
    assert res.status_code == 200

    res = client.get("/api/journal?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    res = client.get("/api/activity?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    res = client.get("/api/night?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    res = client.get("/api/sleep?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    res = client.get("/api/strain?days=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"


def _seed_healthspan(engine: Engine) -> None:
    week1 = dt.date(2026, 10, 19)
    factors_data = [
        {
            "key": "sleep_regularity",
            "name": "Pravidelnost spánku",
            "value": 78.0,
            "unit": "%",
            "goal": "≥ 85 %",
            "hr": 0.95,
            "years": -0.3,
            "has_data": True,
        },
        {
            "key": "sleep_duration",
            "name": "Délka spánku",
            "value": 7.1,
            "unit": "h",
            "goal": "7\u20139 h",
            "hr": 1.0,
            "years": 0.0,
            "has_data": True,
        },
        {
            "key": "moderate_activity",
            "name": "Minuty v zónách 1\u20133",
            "value": 210.0,
            "unit": "min/týden",
            "goal": "≥ 150 min",
            "hr": 0.801,
            "years": -2.6,
            "has_data": True,
        },
        {
            "key": "vigorous_activity",
            "name": "Minuty v zónách 4\u20135",
            "value": 22.0,
            "unit": "min/týden",
            "goal": "≥ 75 min",
            "hr": None,
            "years": None,
            "has_data": True,
            "counted_in": "moderate_activity",
        },
        {
            "key": "strength_training",
            "name": "Posilování",
            "value": 3.2,
            "unit": "h/týden",
            "goal": "1\u20132,5 h",
            "hr": 0.92,
            "years": -0.9,
            "has_data": True,
        },
        {
            "key": "steps",
            "name": "Kroky",
            "value": 8900.0,
            "unit": "/den",
            "goal": "≥ 8 000/den",
            "hr": 0.85,
            "years": -1.9,
            "has_data": True,
        },
        {
            "key": "resting_hr",
            "name": "Klidový tep",
            "value": 54.0,
            "unit": "bpm",
            "goal": "≤ 60 bpm",
            "hr": 0.95,
            "years": -0.6,
            "has_data": True,
        },
        {
            "key": "vo2max",
            "name": "VO2max",
            "value": None,
            "unit": "ml/kg/min",
            "goal": "\u2014",
            "hr": None,
            "years": None,
            "has_data": False,
        },
        {
            "key": "body_composition",
            "name": "Podíl tělesného tuku",
            "value": 16.5,
            "unit": "%",
            "goal": "podle věku",
            "hr": 1.0,
            "years": 0.0,
            "has_data": True,
        },
    ]
    with engine.begin() as conn:
        for i in range(4):
            w = week1 - dt.timedelta(weeks=3 - i)
            conn.execute(
                text(
                    "INSERT INTO healthspan_weekly (week_start, delta_years, factors, "
                    "factors_with_data, age, algo_version, source) VALUES "
                    "(:w, -2.6, CAST(:f AS jsonb), 8, 42, 1, 'worker') "
                    "ON CONFLICT (week_start) DO UPDATE SET delta_years = EXCLUDED.delta_years"
                ),
                {"w": w, "f": json.dumps(factors_data)},
            )


def test_api_healthspan(migrated_db: str, owner: Engine) -> None:
    engine = get_engine(Role.owner)
    app = create_app(Settings())
    client = TestClient(app)

    # 1. Empty state
    res = client.get("/api/healthspan")
    assert res.status_code == 200
    data = res.json()
    assert data["has_enough_data"] is False
    assert data["latest"] is None
    assert data["history"] == []

    # 2. Seed healthspan_weekly rows
    _seed_healthspan(engine)

    # 3. Successful fetch with data
    res = client.get("/api/healthspan")
    assert res.status_code == 200
    data = res.json()
    assert data["has_enough_data"] is True
    assert data["latest"] is not None
    assert data["latest"]["delta_years"] == -2.6
    assert data["latest"]["change"] is None
    assert data["latest"]["age"] == 42
    assert data["latest"]["biological_age"] == 39.4
    assert data["latest"]["factors_with_data"] == 8
    assert len(data["latest"]["factors"]) == 9
    assert len(data["history"]) == 4

    # 4. Bad request validation
    res = client.get("/api/healthspan?weeks=bad")
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"


def test_web_journal_writes_and_security(migrated_db: str, owner: Engine) -> None:
    # Writes only accept the last 14 days, so the test logs relative to today.
    log_day = (today() - dt.timedelta(days=1)).isoformat()

    # Dev mode: web_allowed_users is empty -> write routes return 403
    dev_settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        web_journal_database_url=_role_url(migrated_db, "web_journal"),
        timezone="Europe/Prague",
        web_allowed_users=[],
    )
    dev_client = TestClient(create_app(dev_settings), base_url="http://testserver")
    dev_csrf_headers = {
        "Origin": "http://testserver",
        "X-Healthstats": "1",
        "Content-Type": "application/json",
    }
    res = dev_client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol"},
        headers=dev_csrf_headers,
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    res = dev_client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers={"Origin": "http://testserver", "X-Healthstats": "1"},
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # GET /api/journal reports can_write: false in dev mode (empty web_allowed_users)
    res = dev_client.get("/api/journal?date=2026-10-25")
    assert res.status_code == 200
    assert res.json()["can_write"] is False

    settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        web_journal_database_url=_role_url(migrated_db, "web_journal"),
        timezone="Europe/Prague",
        web_allowed_users=["testuser"],
        web_user_header="X-authentik-username",
    )
    app = create_app(settings)
    client = TestClient(app, base_url="http://testserver")

    csrf_headers = {
        "Origin": "http://testserver",
        "X-Healthstats": "1",
        "Content-Type": "application/json",
        "X-authentik-username": "testuser",
    }

    # 1. GET-only elsewhere -> 405
    user_header = {"X-authentik-username": "testuser"}
    res = client.post("/api/day", json={}, headers=user_header)
    assert res.status_code == 405
    res = client.post("/api/journal", json={}, headers=user_header)
    assert res.status_code == 405
    res = client.post("/api/journal/entries", json={}, headers=csrf_headers)
    assert res.status_code == 405

    # 2. CSRF checks on PUT
    # Missing Origin and Referer
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={"X-Healthstats": "1", "Content-Type": "application/json"},
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # Foreign Origin
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={
            "Origin": "http://evil.com",
            "X-Healthstats": "1",
            "Content-Type": "application/json",
        },
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # Foreign Referer when Origin is absent
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={
            "Referer": "http://evil.com/page",
            "X-Healthstats": "1",
            "Content-Type": "application/json",
        },
    )
    assert res.status_code == 403

    # Missing custom header X-Healthstats
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={"Origin": "http://testserver", "Content-Type": "application/json"},
    )
    assert res.status_code == 403

    # Wrong content type
    res = client.put(
        "/api/journal/entries",
        content=b'{"date": "2026-10-25"}',
        headers={"Origin": "http://testserver", "X-Healthstats": "1", "Content-Type": "text/plain"},
    )
    assert res.status_code == 403

    # Referer matching Host when Origin is absent passes CSRF
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={
            "Referer": "http://testserver/denik",
            "X-Healthstats": "1",
            "Content-Type": "application/json",
            "X-authentik-username": "testuser",
        },
    )
    assert res.status_code == 200

    # Scheme mismatch: expected http, received https
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={**csrf_headers, "Origin": "https://testserver"},
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # Scheme match with X-Forwarded-Proto
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={
            **csrf_headers,
            "Origin": "https://testserver",
            "X-Forwarded-Proto": "https, http",
        },
    )
    assert res.status_code == 200

    # Scheme mismatch with X-Forwarded-Proto
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2},
        headers={
            **csrf_headers,
            "Origin": "http://testserver",
            "X-Forwarded-Proto": "https",
        },
    )
    assert res.status_code == 403

    # 3. CSRF checks on DELETE
    # Missing custom header
    res = client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers={"Origin": "http://testserver", "X-authentik-username": "testuser"},
    )
    assert res.status_code == 403

    # Foreign Origin
    res = client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers={
            "Origin": "http://evil.com",
            "X-Healthstats": "1",
            "X-authentik-username": "testuser",
        },
    )
    assert res.status_code == 403

    # An evening without habits stays one only until a habit is logged
    empty_day = (dt.date.fromisoformat(log_day) - dt.timedelta(days=3)).isoformat()
    for behavior, expected in (("none", ["none"]), ("sauna", ["sauna"]), ("none", ["sauna"])):
        res = client.put(
            "/api/journal/entries",
            json={"date": empty_day, "behavior": behavior, "amount": None},
            headers=csrf_headers,
        )
        assert res.status_code == 200
        assert [e["behavior"] for e in res.json()["entries"] if e["active"]] == expected
        assert res.json()["logged_time"] is None  # the coach logged nothing

    # 4. Upsert (PUT) and verify source is 'web'
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 2, "note": "beer"},
        headers=csrf_headers,
    )
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    data = res.json()
    assert data["log_date"] == log_day
    assert any(e["behavior"] == "alcohol" and e["amount"] == 2.0 for e in data["entries"])

    with owner.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT source, amount, note, deleted_at FROM journal_entries "
                    f"WHERE local_date = '{log_day}' AND behavior = 'alcohol'"
                )
            )
            .mappings()
            .one()
        )
        assert row["source"] == "web"
        assert row["amount"] == 2.0
        assert row["note"] == "beer"
        assert row["deleted_at"] is None

    # 5. Update amount (PUT again)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 4, "note": "wine"},
        headers=csrf_headers,
    )
    assert res.status_code == 200
    with owner.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT source, amount, note FROM journal_entries "
                    f"WHERE local_date = '{log_day}' AND behavior = 'alcohol'"
                )
            )
            .mappings()
            .one()
        )
        assert row["source"] == "web"
        assert row["amount"] == 4.0
        assert row["note"] == "wine"

    # 5b. The app's stepper sends note null: an existing note is kept
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 5, "note": None},
        headers=csrf_headers,
    )
    assert res.status_code == 200
    with owner.connect() as conn:
        kept = conn.execute(
            text(
                "SELECT amount, note FROM journal_entries "
                f"WHERE local_date = '{log_day}' AND behavior = 'alcohol'"
            )
        ).one()
        assert (kept.amount, kept.note) == (5, "wine")

    # 6. Delete (soft delete)
    delete_headers = {
        "Origin": "http://testserver",
        "X-Healthstats": "1",
        "X-authentik-username": "testuser",
    }
    res = client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers=delete_headers,
    )
    assert res.status_code == 200
    assert res.json()["deleted"] is True
    with owner.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT deleted_at FROM journal_entries "
                    f"WHERE local_date = '{log_day}' AND behavior = 'alcohol'"
                )
            )
            .mappings()
            .one()
        )
        assert row["deleted_at"] is not None

    # 6b. An older evening of the window: the reply shows that evening, the insights still
    # end today
    older_day = (today() - dt.timedelta(days=5)).isoformat()
    res = client.put(
        "/api/journal/entries",
        json={"date": older_day, "behavior": "sauna", "amount": None},
        headers=csrf_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["date"] == today().isoformat()
    assert data["log_date"] == older_day
    assert [e["behavior"] for e in data["entries"]] == ["sauna"]

    res = client.get(f"/api/journal?log_date={older_day}", headers=user_header)
    assert res.status_code == 200
    assert [e["behavior"] for e in res.json()["entries"]] == ["sauna"]

    # 7. Delete 404 (already deleted or nonexistent)
    res = client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers=delete_headers,
    )
    assert res.status_code == 404
    assert res.json()["error"] == "not_found"

    res = client.delete(
        f"/api/journal/entries?date={log_day}&behavior=sauna",
        headers=delete_headers,
    )
    assert res.status_code == 404

    # 8. Validation errors
    # Bad behavior
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "Invalid-Behavior!"},
        headers=csrf_headers,
    )
    assert res.status_code == 400
    assert res.json()["error"] == "bad_request"

    # Bad amount (< 0)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": -1},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Bad amount (> 9999.99)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 10000},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Amount as string "2"
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": "2"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Amount as string "NaN"
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": "NaN"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # NaN literal in JSON body
    res = client.put(
        "/api/journal/entries",
        content=f'{{"date": "{log_day}", "behavior": "alcohol", "amount": NaN}}'.encode(),
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Amount 9999.995 (quantizes to 10000.00 / has > 2 decimals)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 9999.995},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Amount 1.234 (> 2 decimals)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "amount": 1.234},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Bad note (> 200 chars)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "note": "x" * 201},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Note with control characters (\x00, \n, \x1f)
    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "note": "hello\x00world"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "note": "hello\nworld"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    res = client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol", "note": "hello\x1fworld"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Date in future
    res = client.put(
        "/api/journal/entries",
        json={"date": (today() + dt.timedelta(days=1)).isoformat(), "behavior": "alcohol"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Date older than 14 days
    res = client.put(
        "/api/journal/entries",
        json={"date": (today() - dt.timedelta(days=15)).isoformat(), "behavior": "alcohol"},
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Body > 2 kB with Content-Length
    res = client.put(
        "/api/journal/entries",
        content=b"x" * 2049,
        headers=csrf_headers,
    )
    assert res.status_code == 400

    # Chunked body > 2 kB without Content-Length
    def _gen_chunks() -> Iterator[bytes]:
        yield b'{"date": "2026-10-25", "behavior": "alcohol", "note": "'
        yield b"x" * 2000
        yield b'"}'

    res = client.put(
        "/api/journal/entries",
        content=_gen_chunks(),
        headers=csrf_headers,
    )
    assert res.status_code == 400
    assert "2 kB" in res.json()["detail"]

    # 9. 403 for disallowed user
    auth_settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        web_journal_database_url=_role_url(migrated_db, "web_journal"),
        web_allowed_users=["allowed_user"],
        web_user_header="X-authentik-username",
    )
    auth_client = TestClient(create_app(auth_settings), base_url="http://testserver")
    res = auth_client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol"},
        headers={**csrf_headers, "X-authentik-username": "disallowed_user"},
    )
    assert res.status_code == 403
    assert res.json()["error"] == "forbidden"

    # 10. 503 when web_journal_database_url is unset
    disabled_settings = Settings(
        database_url=migrated_db,
        ro_database_url=migrated_db,
        web_journal_database_url=None,
        web_allowed_users=["allowed_user"],
        web_user_header="X-authentik-username",
    )
    disabled_client = TestClient(create_app(disabled_settings), base_url="http://testserver")
    res = disabled_client.put(
        "/api/journal/entries",
        json={"date": log_day, "behavior": "alcohol"},
        headers={**csrf_headers, "X-authentik-username": "allowed_user"},
    )
    assert res.status_code == 503
    assert res.json()["error"] == "journal_writes_disabled"

    res = disabled_client.delete(
        f"/api/journal/entries?date={log_day}&behavior=alcohol",
        headers={**delete_headers, "X-authentik-username": "allowed_user"},
    )
    assert res.status_code == 503
    assert res.json()["error"] == "journal_writes_disabled"

    # GET /api/journal reports can_write: false when URL unset
    res = disabled_client.get(
        "/api/journal?date=2026-10-25",
        headers={"X-authentik-username": "allowed_user"},
    )
    assert res.status_code == 200
    assert res.json()["can_write"] is False
    assert res.status_code == 200
    assert res.json()["can_write"] is False


FIXTURES_DIR = Path(__file__).resolve().parents[1] / "web" / "src" / "fixtures" / "api"
FIXTURE_ENDPOINTS = {
    "day": "/api/day?date=2026-10-25",
    "recovery": "/api/recovery?date=2026-10-25&days=30",
    "sleep": "/api/sleep?date=2026-10-25",
    "strain": "/api/strain?date=2026-10-25",
    "nutrition": "/api/nutrition?date=2026-10-25",
    "trends": "/api/trends?date=2026-10-25&days=30",
    "calendar": "/api/calendar?month=2026-10",
    "journal": "/api/journal?date=2026-10-25&days=60",
    "report": "/api/report?period=week&end=2026-10-25",
    "healthspan": "/api/healthspan",
    "activity": "/api/activity?date=2026-10-25&days=30",
    "night": "/api/night?date=2026-10-25&days=30",
}


def _shape(value: Any) -> Any:
    """Reduce a JSON value to its structure: keys and value types, not the values."""
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        shapes = {json.dumps(_shape(v), sort_keys=True) for v in value}
        return [json.loads(s) for s in sorted(shapes)]
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "null"


def test_api_fixtures_match_responses(migrated_db: str, owner: Engine) -> None:
    """The frontend type-checks web/src/fixtures/api/*.json against its response types
    (web/src/fixtures.ts), so the fixtures must have the shape the API really returns.
    Regenerate them with HC_UPDATE_WEB_FIXTURES=1."""
    with owner.begin() as conn:
        _seed_test_data(conn, dt.date(2026, 10, 25))
    _seed_healthspan(owner)
    client = TestClient(create_app(Settings(web_allowed_users=[])))

    update = os.environ.get("HC_UPDATE_WEB_FIXTURES") == "1"
    stale = []
    for name, url in FIXTURE_ENDPOINTS.items():
        res = client.get(url)
        assert res.status_code == 200, url
        path = FIXTURES_DIR / f"{name}.json"
        if update:
            # as_of is the time of the test run; pin it so regenerating gives a clean diff.
            sample = {**res.json(), "as_of": "2026-10-25T12:00+01:00"}
            FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n")
        elif not path.exists() or _shape(json.loads(path.read_text())) != _shape(res.json()):
            stale.append(name)
    assert not stale, f"stale fixtures {stale}: run HC_UPDATE_WEB_FIXTURES=1 uv run pytest"


@pytest.mark.parametrize(
    ("components", "sentence"),
    [
        ({"hrv": 1.1, "resting_hr": 0.4}, " HRV je nad tvým normálem a klidový tep pod ním."),
        ({"hrv": 1.8, "resting_hr": -0.3}, " HRV je nad tvým normálem."),
        ({"hrv": -0.1, "resting_hr": 2.0}, " Klidový tep je pod tvým normálem."),
        ({"hrv": -0.1, "sleep_performance": 3.0}, ""),
    ],
)
def test_recovery_summary_says_only_what_holds(components: dict[str, float], sentence: str) -> None:
    assert _vitals_sentence([{"signal": k, "z": z} for k, z in components.items()]) == sentence


def test_one_red_day_is_not_called_overload() -> None:
    assert "Už druhý den" not in _red_sentence(50, [])
    assert "Už druhý den" not in _red_sentence(None, ["temperature"])
    assert "Už druhý den" in _red_sentence(20, [])
    assert "Už druhý den" in _red_sentence(40, ["illness"])


def test_a_worker_that_stopped_is_visible_from_outside(owner: Engine) -> None:
    # Public like /healthz: the monitor has no sign-in.
    client = TestClient(create_app(Settings(web_allowed_users=["valid_user"])))
    assert client.get("/healthz/worker").status_code == 503

    def last_run(ago: str) -> None:
        with owner.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO sync_state (source, data_type, last_attempt_at) "
                    "VALUES ('worker', 'scores', now() - CAST(:ago AS interval)) "
                    "ON CONFLICT (source, data_type) DO UPDATE "
                    "SET last_attempt_at = EXCLUDED.last_attempt_at"
                ),
                {"ago": ago},
            )

    last_run("40 minutes")
    assert client.get("/healthz/worker").json() == {"status": "ok"}
    last_run("2 hours")
    assert client.get("/healthz/worker").status_code == 503
