"""Progress of goals: where they stand and where the current pace leads."""

import datetime as dt

import pytest
from sqlalchemy import Engine, text

from health_coach.db.engine import Role, get_engine
from health_coach.goals import Points, evaluate, open_goals
from health_coach.mcp_server.common import today

DAY = dt.date(2026, 6, 30)
CREATED = DAY - dt.timedelta(days=28)
DEADLINE = DAY + dt.timedelta(days=70)


def _daily(first: float, per_day: float, noise: float = 0.0, days: int = 36) -> Points:
    """Readings up to DAY; `first` is the value on the day the goal was set."""
    return [
        (DAY - dt.timedelta(days=i), first + per_day * (28 - i) + noise * (-1) ** i)
        for i in range(days - 1, -1, -1)
    ]


def test_weight_on_the_way_down() -> None:
    # 90 kg, half a kilo a week: 88 after four weeks, 83 ten weeks later.
    points = _daily(90, -0.5 / 7)
    r = evaluate("weight_kg", points, 85, CREATED, DEADLINE, DAY)
    # Both ends are 7-day means, so both lie 0.2 kg above the line.
    assert (r["start"], r["current"], r["pct"]) == (90.2, 88.2, 38)
    assert r["per_week"] == -0.5
    assert r["projected"] == 83.2
    assert r["on_pace"] == "yes"
    assert evaluate("weight_kg", points, 82, CREATED, DEADLINE, DAY)["on_pace"] == "no"
    assert evaluate("weight_kg", points, 89, CREATED, DEADLINE, DAY)["on_pace"] == "reached"
    # A bulk: the same loss leads away from the target.
    away = evaluate("weight_kg", points, 95, CREATED, DEADLINE, DAY)
    assert (away["pct"], away["on_pace"]) == (-42, "no")


def test_noise_makes_a_close_call_unclear() -> None:
    r = evaluate("weight_kg", _daily(90, -0.5 / 7, noise=0.8), 83, CREATED, DEADLINE, DAY)
    low, high = r["projected_range"]
    assert low < 83 < high
    assert r["on_pace"] == "unclear"


def test_no_verdict_without_enough_readings_or_a_deadline() -> None:
    few = [(DAY - dt.timedelta(days=i), 90.0) for i in (6, 4, 2, 1, 0)]
    r = evaluate("weight_kg", few, 85, CREATED, DEADLINE, DAY)
    # The first reading came after the goal: it starts there.
    assert (r["start"], r["pct"]) == (90, 0)
    assert "per_week" not in r and "on_pace" not in r
    assert "on_pace" not in evaluate("weight_kg", _daily(90, -0.05), 85, CREATED, None, DAY)
    # The deadline has passed: no pace is needed to tell.
    assert evaluate("weight_kg", few, 85, CREATED, DAY, DAY)["on_pace"] == "no"


def test_direction_comes_from_the_metric() -> None:
    # Resting HR was already below 60 when the goal was set, and rose above it since.
    r = evaluate("resting_hr", _daily(56, 0.25), 60, CREATED, DEADLINE, DAY)
    assert r["pct"] is None
    assert r["on_pace"] == "no"


def test_a_lift_counts_its_best_session() -> None:
    # Every other session is a light one.
    points = [
        (DAY - dt.timedelta(days=7 * i), 100.0 - i - (10 if i % 2 else 0)) for i in range(8, -1, -1)
    ]
    r = evaluate("e1rm:bench", points, 110, CREATED, DEADLINE, DAY)
    assert (r["start"], r["current"], r["pct"]) == (96, 100, 29)


@pytest.fixture
def goals(owner: Engine) -> dt.date:
    day = today()
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO daily_activity (local_date, steps, source) "
                "SELECT :d - i, CASE WHEN i = 0 THEN 10 ELSE 9000 END, 'x' "
                "FROM generate_series(0, 40) i"
            ),
            {"d": day},
        )
        conn.execute(
            text(
                "INSERT INTO goals (name, metric, target_value, status, created_at, closed_at, "
                "source) VALUES "
                "('steps', 'steps', 10000, 'open', now() - interval '20 days', NULL, 'chat'), "
                "('old', 'e1rm_kg', 140, 'open', now() - interval '20 days', NULL, 'chat'), "
                "('no target', 'steps', NULL, 'open', now() - interval '20 days', NULL, 'chat'), "
                "('done', 'steps', 8000, 'achieved', now() - interval '20 days', "
                " now() - interval '5 days', 'chat')"
            )
        )
    return day


def test_open_goals(goals: dt.date) -> None:
    with get_engine(Role.ro).connect() as conn:
        now = {g["name"]: g for g in open_goals(conn, goals)}
        ten_days_ago = {g["name"] for g in open_goals(conn, goals - dt.timedelta(days=10))}
        assert open_goals(conn, goals - dt.timedelta(days=30)) == []
    # Today's steps are not all there yet.
    assert now["steps"]["current"] == 9000
    assert now["steps"]["last_reading"] == (goals - dt.timedelta(days=1)).isoformat()
    for name in ("old", "no target"):  # listed, not evaluated
        assert now[name]["current"] is None and now[name]["on_pace"] is None
    assert "done" not in now and "done" in ten_days_ago
