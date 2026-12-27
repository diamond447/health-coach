"""Numbers on the web screens that used to count weigh-ins as days, today as a whole day,
or one gym session twice."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text

from health_coach.db.engine import Role, get_engine
from health_coach.mcp_server.common import today
from health_coach.mcp_server.tools.analytics import compare_periods, load_recovery_inputs
from health_coach.web import queries

PRAGUE = ZoneInfo("Europe/Prague")


def _insert(owner: Engine, sql: str, rows: list[dict[str, object]]) -> None:
    with owner.begin() as conn:
        conn.execute(text(sql), rows)


def _weigh(owner: Engine, days_ago: int, kg: float) -> None:
    day = today() - dt.timedelta(days=days_ago)
    _insert(
        owner,
        "INSERT INTO body_metrics (local_date, ts, weight_kg, source) VALUES (:d, :ts, :kg, 'x')",
        [{"d": day, "ts": dt.datetime.combine(day, dt.time(7), PRAGUE), "kg": kg}],
    )


def _eat(owner: Engine, days_ago: int, kcal: int) -> None:
    day = today() - dt.timedelta(days=days_ago)
    _insert(
        owner,
        "INSERT INTO nutrition_entries (local_date, ts, meal, description, kcal, protein_g, "
        "carbs_g, fat_g, confidence, source) "
        "VALUES (:d, :ts, 'lunch', 'food', :kcal, 100, 200, 80, 'exact', 'x')",
        [{"d": day, "ts": dt.datetime.combine(day, dt.time(12), PRAGUE), "kcal": kcal}],
    )


def test_weight_rate_is_per_week_with_sparse_weigh_ins(owner: Engine) -> None:
    # Every third day, 0.1 kg less each time: about 0.23 kg a week. The seventh weigh-in
    # back is 18 days old, which showed a loss more than twice as fast.
    for i in range(20):
        _weigh(owner, days_ago=3 * i, kg=80 + 0.1 * i)
    with get_engine(Role.ro).connect() as conn:
        assert queries.query_trends(conn, days=90)["weight"]["rate"] == pytest.approx(
            -0.23, abs=0.03
        )


def test_today_does_not_lower_the_intake_averages(owner: Engine) -> None:
    for i in range(30):
        _weigh(owner, days_ago=i, kg=80)
        _eat(owner, days_ago=i, kcal=300 if i == 0 else 2500)
    with get_engine(Role.ro).connect() as conn:
        assert queries.query_trends(conn, days=30)["kcal"]["avg"] == 2500
        assert queries.query_report(conn)["tiles"]["kcal"]["val"] == 2500
        balance = queries.query_nutrition(conn)["energy_balance"]
    assert balance["tdee"] == 2500
    assert balance["mean_14_balance"] == 0


def test_no_target_is_invented(owner: Engine) -> None:
    with get_engine(Role.ro).connect() as conn:
        assert queries.query_trends(conn)["kcal"]["target"] is None


def test_load_ratio_is_the_same_on_the_web_and_for_the_coach(owner: Engine) -> None:
    # Three weeks at a load of 50, then a week with four days of data at 100. Today has
    # hardly begun. Strain (8.3 and 13.3) would give only 1.52.
    days = [(i, 50) for i in range(8, 29)] + [(i, 100) for i in (1, 3, 4, 6)] + [(0, 5)]
    _insert(
        owner,
        "INSERT INTO daily_scores (local_date, strain, cardio_load, muscular_load, algo_version,"
        " source) VALUES (:d, 10, :c, 20, 2, 'worker')",
        [{"d": today() - dt.timedelta(days=i), "c": load - 20} for i, load in days],
    )
    with get_engine(Role.ro).connect() as conn:
        web = queries.query_trends(conn)["strain"]["acwr"]
        coach = load_recovery_inputs(conn, today()).acute_chronic
    assert web == coach == 1.72  # 100 / (1450 / 25)

    # Two measured days are no week: a hard session on one of them is not an overload.
    _insert(
        owner,
        "DELETE FROM daily_scores WHERE local_date = :d",
        [{"d": today() - dt.timedelta(days=i)} for i in (3, 6)],
    )
    with get_engine(Role.ro).connect() as conn:
        assert load_recovery_inputs(conn, today()).acute_chronic is None


def test_gym_session_without_an_end_hides_no_workout(owner: Engine) -> None:
    day = dt.date(2026, 10, 2)
    at = dt.datetime(2026, 10, 2, 7, tzinfo=PRAGUE)
    _insert(
        owner,
        "INSERT INTO strength_sessions (external_id, local_date, start_ts, source) "
        "VALUES ('open', :d, :st, 'opengym')",
        [{"d": day - dt.timedelta(days=1), "st": at - dt.timedelta(hours=14)}],
    )
    _insert(
        owner,
        "INSERT INTO exercise_sessions (external_id, local_date, start_ts, end_ts, activity_type, "
        "duration_min, source) VALUES ('yoga', :d, :st, :et, 'yoga', 60, 'x')",
        [{"d": day, "st": at, "et": at + dt.timedelta(hours=1)}],
    )
    with get_engine(Role.ro).connect() as conn:
        assert conn.execute(text("SELECT activity_type FROM v_exercise")).all() == [("yoga",)]


def test_gym_session_also_tracked_by_the_watch_counts_once(owner: Engine) -> None:
    day = today()

    def at(hour: int, minute: int = 0) -> dt.datetime:
        return dt.datetime.combine(day, dt.time(hour, minute), PRAGUE)

    _insert(
        owner,
        "INSERT INTO strength_sessions (external_id, routine_name, local_date, start_ts, end_ts, "
        "source) VALUES ('gym', 'Push', :d, :st, :et, 'opengym')",
        [{"d": day, "st": at(7), "et": at(8)}],
    )
    _insert(
        owner,
        "INSERT INTO exercise_sessions (external_id, local_date, start_ts, end_ts, activity_type, "
        "duration_min, distance_km, source) VALUES (:id, :d, :st, :et, :t, :m, :km, 'x')",
        [
            dict(d=day, id=t, t=t, st=st, et=et, m=minutes, km=km)
            for t, st, et, minutes, km in (
                ("workout", at(6, 55), at(8, 5), 70, None),  # the watch's copy
                ("running", at(7), at(7, 10), 10, 1.5),  # a warm-up run in the gym
                ("biking", at(7, 55), at(8, 25), 30, None),  # a ride right after it
            )
        ],
    )
    with get_engine(Role.ro).connect() as conn:
        for data in (queries.query_day(conn), queries.query_strain(conn)):
            assert sorted(a["type"] for a in data["activities"]) == [
                "biking",
                "running",
                "strength",
            ]
        assert queries.query_calendar(conn)["stats"]["workouts_total"] == 3
        for source in ("v_daily", "daily_range(CURRENT_DATE, CURRENT_DATE)"):
            minutes = conn.execute(
                text(f"SELECT exercise_min FROM {source} WHERE local_date = :d"), {"d": day}
            ).scalar_one()
            assert minutes == 40


def test_today_does_not_lower_strain_and_activity_averages(owner: Engine) -> None:
    # A review of the last week, opened in the morning: today has a strain of 1 so far.
    for i in range(14):
        day = today() - dt.timedelta(days=i)
        _insert(
            owner,
            "INSERT INTO daily_scores (local_date, strain, cardio_load, algo_version, source) "
            "VALUES (:d, :s, :c, 2, 'worker')",
            [{"d": day, "s": 12 if i else 1, "c": 60 if i else 2}],
        )
        _insert(
            owner,
            "INSERT INTO daily_activity (local_date, steps, active_zone_minutes, calories_out) "
            "VALUES (:d, :s, :a, :c)",
            [{"d": day, "s": 9000 if i else 200, "a": 40 if i else 0, "c": 2600 if i else 700}],
        )
    with get_engine(Role.ro).connect() as conn:
        report = queries.query_report(conn)["tiles"]["strain"]
        assert (report["val"], report["delta"]) == (12, 0)
        trends = queries.query_trends(conn)["strain"]
        assert trends["avg"] == 12
        assert trends["cardio_avg"] == report["cardio_avg"]
        assert trends["series"][-1]["val"] == 1  # the chart still shows today
        activity = queries.query_activity(conn)
        assert [activity[k]["avg"] for k in ("steps", "active_minutes", "calories_out")] == [
            9000,
            40,
            2600,
        ]
    a, b = today() - dt.timedelta(days=13), today() - dt.timedelta(days=6)
    result = compare_periods(["steps"], a, b - dt.timedelta(days=1), b, today())
    steps = dict(zip(result["columns"], result["rows"][0], strict=True))
    assert (steps["mean_a"], steps["mean_b"], steps["days_b"]) == (9000, 9000, 6)


def test_an_old_review_is_not_shown_for_a_period_without_one(owner: Engine) -> None:
    written = dt.datetime.combine(today() - dt.timedelta(days=60), dt.time(20), PRAGUE)
    _insert(
        owner,
        "INSERT INTO coach_log (ts, kind, title, body) VALUES (:ts, 'review', 'Old', 'x')",
        [{"ts": written}],
    )
    with get_engine(Role.ro).connect() as conn:
        assert queries.query_report(conn)["coach_review"] is None
        old_week = (written.date() - dt.timedelta(days=1)).isoformat()
        assert queries.query_report(conn, end_str=old_week)["coach_review"]["title"] == "Old"


def test_a_logged_meal_does_not_look_like_a_watch_sync(owner: Engine) -> None:
    synced = dt.datetime.now(PRAGUE).replace(microsecond=0) - dt.timedelta(days=3)
    _insert(
        owner,
        "INSERT INTO daily_activity (local_date, steps, updated_at) VALUES (:d, 5000, :u)",
        [{"d": synced.date(), "u": synced}],
    )
    _eat(owner, days_ago=0, kcal=500)
    with get_engine(Role.ro).connect() as conn:
        assert queries.query_day(conn)["as_of"] == synced.isoformat(timespec="minutes")


def test_hard_sets_are_the_same_on_the_web_and_for_the_coach(owner: Engine) -> None:
    day = today()
    start = dt.datetime.combine(day, dt.time(10), PRAGUE)
    _insert(owner, "INSERT INTO exercises (id, name, source) VALUES ('bench', 'Bench', 'x')", [{}])
    _insert(
        owner,
        "INSERT INTO strength_sessions (id, external_id, local_date, start_ts, end_ts, source) "
        "VALUES (1, 'w', :d, :s, :e, 'x')",
        [{"d": day, "s": start, "e": start + dt.timedelta(hours=1)}],
    )
    _insert(  # RIR 5 is a light set
        owner,
        "INSERT INTO strength_sets (session_id, external_id, exercise_id, set_no, reps, "
        "weight_kg, rir) VALUES (1, :ext, 'bench', :n, 8, 60, :rir)",
        [{"ext": f"s{n}", "n": n, "rir": rir} for n, rir in enumerate((None, 1, 4, 5))],
    )
    with get_engine(Role.ro).connect() as conn:
        coach = conn.execute(
            text("SELECT hard_sets FROM daily_range(:d, :d)"), {"d": day}
        ).scalar_one()
        assert coach == 3
        assert queries.query_day(conn)["activities"][0]["hard_sets"] == 3
        assert queries.query_strain(conn)["activities"][0]["hard_sets"] == 3
