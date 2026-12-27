import datetime as dt
import json
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from mcp import Client
from sqlalchemy import Engine, text

from health_coach.mcp_server.common import today
from health_coach.mcp_server.server import create_server
from tests.mcp_result import json_result

pytestmark = pytest.mark.anyio
PRAGUE = ZoneInfo("Europe/Prague")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def call(tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    async with Client(create_server()) as client:
        result = await client.call_tool(tool, args or {})
    return json_result(result)


async def call_error(tool: str, args: dict[str, Any]) -> str:
    async with Client(create_server()) as client:
        result = await client.call_tool(tool, args)
    assert result.is_error
    return " ".join(getattr(c, "text", "") for c in result.content)


def _seed(owner: Engine) -> None:
    day = today()
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO targets (effective_from, phase, kcal, protein_g, weekly_rate_min_kg, "
                "weekly_rate_max_kg, reason) VALUES (:d, 'bulk', 2700, 150, 0.2, 0.35, 'start')"
            ),
            {"d": day - dt.timedelta(days=60)},
        )
        for i in range(21):
            d = day - dt.timedelta(days=20 - i)
            conn.execute(
                text(
                    "INSERT INTO body_metrics (ts, local_date, weight_kg, source) "
                    "VALUES (:ts, :d, :kg, 'chat')"
                ),
                {"ts": dt.datetime.combine(d, dt.time(7), dt.UTC), "d": d, "kg": 78 + 0.04 * i},
            )
            conn.execute(
                text(
                    "INSERT INTO nutrition_entries (ts, local_date, meal, description, kcal, "
                    "protein_g, carbs_g, fat_g, confidence) VALUES "
                    "(:ts, :d, 'lunch', 'rice and chicken', 2650, 160, 300, 70, 'estimated')"
                ),
                {"ts": dt.datetime.combine(d, dt.time(12), dt.UTC), "d": d},
            )
            conn.execute(
                text("INSERT INTO daily_activity (local_date, steps) VALUES (:d, 9000)"),
                {"d": d},
            )
        conn.execute(
            text(
                "INSERT INTO coach_log (kind, title, body, tags) VALUES "
                "('decision', 'Start bulk', 'Start at 2700 kcal.', '{targets}')"
            )
        )


async def test_tools_are_listed_with_annotations() -> None:
    async with Client(create_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    read_tools = {
        "get_context_snapshot",
        "get_schema",
        "get_data_coverage",
        "query_sql",
        "get_weekly_summary",
        "get_scores",
    }
    assert read_tools <= set(tools)
    for tool in tools.values():
        assert tool.annotations is not None, tool.name
        assert tool.annotations.destructive_hint is not None, tool.name
        assert tool.annotations.idempotent_hint is not None, tool.name
        if tool.name in read_tools:
            assert tool.annotations.read_only_hint is True, tool.name


async def test_context_snapshot(owner: Engine) -> None:
    _seed(owner)
    snap = await call("get_context_snapshot")
    assert snap["targets"]["phase"] == "bulk"
    assert snap["weight"]["rate_vs_target"] == "in band"  # 0.28 kg/week
    assert len(snap["last_7_days"]["rows"]) == 7
    assert snap["coach_log_recent"]["rows"][0][3] == "Start bulk"
    assert any("stale" in w or "no sync" in w for w in snap["warnings"])
    # The snapshot must stay small enough for every conversation start.
    assert len(json.dumps(snap)) < 8000


async def test_context_snapshot_on_empty_db(owner: Engine) -> None:
    snap = await call("get_context_snapshot")
    assert snap["targets"] is None
    assert "no targets set yet: use set_targets" in snap["warnings"]


async def test_query_sql(owner: Engine) -> None:
    _seed(owner)
    res = await call(
        "query_sql",
        {
            "sql": "SELECT local_date, kcal_in FROM v_daily WHERE kcal_in IS NOT NULL "
            "AND local_date::text LIKE '20%' ORDER BY local_date",
            "max_rows": 5,
        },
    )
    assert res["columns"] == ["local_date", "kcal_in"]
    assert len(res["rows"]) == 5
    assert res["truncated"] is True


async def test_query_sql_rejects_writes(owner: Engine) -> None:
    msg = await call_error("query_sql", {"sql": "DELETE FROM coach_log"})
    assert "rejected" in msg


async def test_query_sql_reports_db_errors(owner: Engine) -> None:
    msg = await call_error("query_sql", {"sql": "SELECT no_such_column FROM v_daily"})
    assert "no_such_column" in msg


async def test_calls_are_audited(owner: Engine) -> None:
    await call("query_sql", {"sql": "SELECT 1 AS one"})
    await call_error("query_sql", {"sql": "DROP TABLE goals"})
    with owner.connect() as conn:
        rows = conn.execute(
            text("SELECT tool, rows_returned, error FROM mcp_audit ORDER BY id")
        ).all()
    assert [(r.tool, r.rows_returned) for r in rows] == [("query_sql", 1), ("query_sql", None)]
    assert rows[1].error and "rejected" in rows[1].error


async def test_the_audit_does_not_keep_what_was_written(owner: Engine) -> None:
    await call(
        "write_coach_log",
        {"kind": "observation", "title": "Knee", "body": "knee hurts since Monday"},
    )
    await call(
        "log_meal",
        {
            "meal": "lunch",
            "items": [
                {
                    "description": "svíčková",
                    "kcal": 700,
                    "protein_g": 40,
                    "carbs_g": 60,
                    "fat_g": 30,
                }
            ],
        },
    )
    with owner.connect() as conn:
        kept = (
            conn.execute(
                text(
                    "SELECT coalesce(args::text, '') || coalesce(error, '') "
                    "FROM mcp_audit WHERE tool <> 'query_sql'"
                )
            )
            .scalars()
            .all()
        )
        args = conn.execute(text("SELECT args FROM mcp_audit WHERE tool = 'log_meal'")).scalar_one()
    assert len(kept) == 2
    assert not any(word in row for row in kept for word in ("knee", "svíčková", "700"))
    assert args["items"] == "1 items"


async def test_get_schema(owner: Engine) -> None:
    overview = await call("get_schema")
    names = {r["name"] for r in overview["relations"]}
    assert {"v_daily", "nutrition_entries", "coach_log"} <= names
    assert names.isdisjoint({"oauth_tokens", "raw_payloads", "mcp_audit"})
    detail = await call("get_schema", {"table": "v_weight_trend"})
    assert any(c["name"] == "weekly_rate_kg" for c in detail["columns"])
    assert detail["examples"]


async def test_get_data_coverage(owner: Engine) -> None:
    _seed(owner)
    cov = await call("get_data_coverage")
    by_type = {r[0]: r for r in cov["coverage"]["rows"]}
    assert by_type["weight"][3] == 21
    assert by_type["sleep"][1] is None
    assert by_type["heart_rate"][1:] == [None, None, 0]


async def test_heart_rate_coverage_uses_local_days(owner: Engine) -> None:
    day = today()
    old = day - dt.timedelta(days=100)
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO heart_rate_samples (ts, bpm) VALUES (:ts, 60)"),
            [
                # 00:30 local time on the first day, still the previous day in UTC
                {"ts": dt.datetime.combine(old, dt.time(0, 30), PRAGUE)},
                {"ts": dt.datetime.combine(day - dt.timedelta(days=2), dt.time(12), PRAGUE)},
                {"ts": dt.datetime.combine(day - dt.timedelta(days=2), dt.time(13), PRAGUE)},
                {"ts": dt.datetime.combine(day, dt.time(0, 5), PRAGUE)},
            ],
        )
    cov = await call("get_data_coverage")
    by_type = {r[0]: r for r in cov["coverage"]["rows"]}
    assert by_type["heart_rate"][1:] == [old.isoformat(), day.isoformat(), 2]


async def test_views_that_replaced_tools(owner: Engine) -> None:
    """get_daily_overview, get_weight_trend and search_exercises were one plain SELECT each."""
    _seed(owner)
    for relation, rows in (("v_daily", 7), ("v_weight_trend", 14), ("exercises", 0)):
        examples = (await call("get_schema", {"table": relation}))["examples"]
        res = await call("query_sql", {"sql": examples[-1]})
        assert len(res["rows"]) == rows, relation


async def test_range_is_capped(owner: Engine) -> None:
    msg = await call_error("get_scores", {"start": "2020-01-01", "end": "2026-01-01"})
    assert "capped" in msg


async def test_optional_arguments_still_take_null(owner: Engine) -> None:
    # The advertised schema no longer mentions it.
    assert (await call("get_scores", {"start": None, "end": None}))["rows"] == []


async def test_weekly_summary(owner: Engine) -> None:
    _seed(owner)
    res = await call("get_weekly_summary")
    assert res["week"]["days_logged"] == 7
    assert res["week"]["kcal_avg"] == 2650
    assert res["week"]["days_kcal_on_target"] == 7
    assert res["week"]["days_protein_on_target"] == 7
    # The smoothed trend lags a fresh linear gain of 0.28 kg/week.
    assert 0.1 <= res["week"]["weight_change_kg"] <= 0.3
    assert "2026-W41" in await call_error("get_weekly_summary", {"iso_week": "41"})


async def test_query_sql_streams_and_bounds_large_results(owner: Engine) -> None:
    res = await call(
        "query_sql",
        {"sql": "SELECT g, md5(g::text) AS h FROM generate_series(1, 5000000) g", "max_rows": 3},
    )
    assert len(res["rows"]) == 3 and res["truncated"] is True
    wide = await call(
        "query_sql",
        {"sql": "SELECT string_agg(md5(g::text), '') AS s FROM generate_series(1, 2000) g"},
    )
    assert wide["rows"][0][0].endswith("...[truncated]")
    many = await call(
        "query_sql",
        {
            "sql": "SELECT string_agg(md5(g::text), '') AS s FROM generate_series(1, 60) g "
            "CROSS JOIN generate_series(1, 2000) n GROUP BY n",
            "max_rows": 2000,
        },
    )
    assert many["truncated"] is True and len(many["rows"]) < 2000


async def test_query_sql_keeps_percent_signs(owner: Engine) -> None:
    res = await call("query_sql", {"sql": "SELECT 'a%b' LIKE 'a%' AS ok"})
    assert res["rows"] == [[True]]


async def test_query_sql_survives_a_terminated_backend(owner: Engine) -> None:
    import anyio

    killed = 0

    def terminate() -> int:
        with owner.connect() as conn:
            n: int = conn.execute(
                text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
                    "WHERE usename = 'coach_ro' AND state = 'active' "
                    "AND query LIKE '%hc_query_sql%' AND pid <> pg_backend_pid()"
                )
            ).scalar_one()
        return n

    async def killer() -> None:
        nonlocal killed
        for _ in range(40):
            await anyio.sleep(0.1)
            killed += await anyio.to_thread.run_sync(terminate)
            if killed:
                return

    slow = (
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 300000000) "
        "SELECT count(*) FROM r"
    )
    async with anyio.create_task_group() as tg:
        tg.start_soon(killer)
        msg = await call_error("query_sql", {"sql": slow})
    assert killed == 1
    assert "query failed: terminating connection" in msg, msg
    # The broken connection left the pool; the next query works.
    res = await call("query_sql", {"sql": "SELECT 1 AS one"})
    assert res["rows"] == [[1]]


def test_query_roles_have_resource_limits(owner: Engine) -> None:
    with owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT r.rolname, r.rolconnlimit, s.setconfig FROM pg_roles r "
                "LEFT JOIN pg_db_role_setting s ON s.setrole = r.oid AND s.setdatabase = 0 "
                "WHERE r.rolname IN ('coach_ro', 'grafana_ro', 'coach_rw')"
            )
        ).all()
    roles = {r.rolname: (r.rolconnlimit, set(r.setconfig or [])) for r in rows}
    assert roles["coach_ro"][0] == 20
    assert {
        "max_parallel_workers_per_gather=0",
        "statement_timeout=5s",
        "idle_in_transaction_session_timeout=30s",
        "work_mem=32MB",
        "lock_timeout=2s",
    } <= roles["coach_ro"][1]
    assert roles["grafana_ro"][0] == 10
    assert "idle_in_transaction_session_timeout=60s" in roles["grafana_ro"][1]
    assert "idle_in_transaction_session_timeout=30s" in roles["coach_rw"][1]
