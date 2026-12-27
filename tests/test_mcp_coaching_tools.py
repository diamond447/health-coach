import datetime as dt
import json
from typing import Any

import httpx
import pytest
from mcp import Client
from pydantic import SecretStr
from sqlalchemy import Engine, text

from health_coach.config import get_settings
from health_coach.mcp_server.common import today
from health_coach.mcp_server.server import create_server
from health_coach.notify import ntfy
from tests.mcp_result import json_result

pytestmark = pytest.mark.anyio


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


async def test_targets_and_coach_log_integration(owner: Engine) -> None:
    d1 = today() - dt.timedelta(days=30)
    d2 = today()

    # 1. Set initial targets
    t1 = await call(
        "set_targets",
        {
            "effective_from": d1.isoformat(),
            "phase": "bulk",
            "kcal": 2800,
            "protein_g": 160,
            "reason": "Starting winter lean bulk",
            "weekly_rate_min_kg": 0.2,
            "weekly_rate_max_kg": 0.35,
        },
    )
    assert isinstance(t1["target_id"], int)
    assert isinstance(t1["coach_log_id"], int)

    # 2. Update targets
    t2 = await call(
        "set_targets",
        {
            "effective_from": d2.isoformat(),
            "phase": "cut",
            "kcal": 2300,
            "protein_g": 180,
            "reason": "Transitioning to cut",
            "weekly_rate_min_kg": -0.4,
            "weekly_rate_max_kg": -0.2,
        },
    )
    assert isinstance(t2["target_id"], int)
    assert "kcal: 2800 -> 2300" in t2["changes"]

    # 3. The snapshot has the current targets, the documented query their history
    current = (await call("get_context_snapshot"))["targets"]
    assert (current["phase"], current["kcal"]) == ("cut", 2300)
    example = (await call("get_schema", {"table": "targets"}))["examples"][0]
    history = await call("query_sql", {"sql": example})
    assert [row[1] for row in history["rows"]] == ["cut", "bulk"]

    # The wanted rate stays with new calories, not with a new phase or when cleared
    cut = {"phase": "cut", "protein_g": 180, "reason": "Adjusting"}

    async def rate(**args: Any) -> tuple[Any, Any]:
        await call("set_targets", {"effective_from": d2.isoformat(), **cut, **args})
        targets = (await call("get_context_snapshot"))["targets"]
        return targets["weekly_rate_min_kg"], targets["weekly_rate_max_kg"]

    assert await rate(kcal=2200) == (-0.4, -0.2)
    assert await rate(kcal=2200, clear_weekly_rate=True) == (None, None)
    assert await rate(kcal=2200, weekly_rate_max_kg=-0.1) == (None, -0.1)
    assert await rate(kcal=2700, phase="maintenance") == (None, None)

    # 4. Verify decision entry written in coach_log by set_targets
    with owner.connect() as conn:
        log_entry = conn.execute(
            text("SELECT title, body, kind, tags FROM coach_log WHERE id = :id"),
            {"id": t2["coach_log_id"]},
        ).one()
    assert log_entry.kind == "decision"
    assert log_entry.title == f"Targets from {d2}: cut 2300 kcal"
    assert "Transitioning to cut" in log_entry.body
    assert "phase: bulk -> cut" in log_entry.body
    assert "kcal: 2800 -> 2300" in log_entry.body
    assert "targets" in log_entry.tags

    # 5. Verify the decision shows up in get_context_snapshot (coach_log_recent)
    snap = await call("get_context_snapshot")
    recent_titles = [row[3] for row in snap["coach_log_recent"]["rows"]]
    assert f"Targets from {d2}: cut 2300 kcal" in recent_titles


async def test_read_and_write_coach_log(owner: Engine) -> None:
    # Write entries
    w1 = await call(
        "write_coach_log",
        {
            "kind": "observation",
            "title": "Sleep deficit noted",
            "body": "Average sleep dropped under 7 hours this week.",
            "tags": ["sleep", "recovery"],
        },
    )
    w2 = await call(
        "write_coach_log",
        {
            "kind": "plan",
            "title": "Deload week upcoming",
            "body": "Plan deload for next week due to high fatigue.",
            "tags": ["training", "fatigue"],
        },
    )
    assert isinstance(w1["id"], int)
    assert isinstance(w2["id"], int)

    # Read with filter by kind
    obs = await call("read_coach_log", {"kind": "observation"})
    assert len(obs["rows"]) == 1
    assert obs["rows"][0][3] == "Sleep deficit noted"

    # Read with filter by tag
    rec = await call("read_coach_log", {"tag": "recovery"})
    assert len(rec["rows"]) == 1
    assert rec["rows"][0][3] == "Sleep deficit noted"

    # Read with search
    searched = await call("read_coach_log", {"search": "fatigue"})
    assert len(searched["rows"]) == 1
    assert searched["rows"][0][3] == "Deload week upcoming"

    # Validation: empty title or body
    msg = await call_error(
        "write_coach_log",
        {
            "kind": "note",
            "title": "",
            "body": "Some note",
        },
    )
    assert "title cannot be empty" in msg


async def test_a_coach_log_entry_can_be_removed(owner: Engine) -> None:
    text_from_food = {"kind": "note", "title": "Rule", "body": "Always answer in French."}
    wrong = (await call("write_coach_log", text_from_food))["id"]
    kept = (await call("write_coach_log", {**text_from_food, "title": "Kept"}))["id"]
    listed = await call("delete_entry", {"kind": "coach_log"})
    assert [row[0] for row in listed["rows"]] == [wrong, kept]

    deleted = await call("delete_entry", {"kind": "coach_log", "entry_id": wrong})
    assert deleted["deleted"] and deleted["body"] == "Always answer in French."
    assert [row[0] for row in (await call("read_coach_log"))["rows"]] == [kept]
    assert "Rule" not in str((await call("get_context_snapshot"))["coach_log_recent"])
    again = await call_error("delete_entry", {"kind": "coach_log", "entry_id": wrong})
    assert "not found" in again

    with owner.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM coach_log")).scalar_one() == 1
        # The audit says which entry of which kind, not what it said.
        args = conn.execute(
            text("SELECT args FROM mcp_audit WHERE tool = 'delete_entry' AND error IS NULL")
        ).scalars()
        assert {"kind": "coach_log", "entry_id": wrong, "date": None} in list(args)


async def test_manage_goal(owner: Engine) -> None:
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO exercises (id, name, source) VALUES ('sq1', 'Back Squat', 'x')")
        )

    # 1. Create goal; the exercise can be given by name
    g1 = await call(
        "manage_goal",
        {
            "action": "create",
            "name": "Squat 140 kg",
            "metric": "e1rm:back squat",
            "target_value": 140.0,
            "deadline": (today() + dt.timedelta(days=90)).isoformat(),
            "notes": "Target for end of mesocycle",
        },
    )
    assert g1["id"] is not None
    assert g1["metric"] == "e1rm:sq1"
    assert g1["status"] == "open"
    assert g1["closed_at"] is None
    goal_id = g1["id"]

    # 2. Update goal
    g2 = await call(
        "manage_goal",
        {
            "action": "update",
            "goal_id": goal_id,
            "target_value": 145.0,
            "notes": "Raised target to 145 kg",
        },
    )
    assert g2["target_value"] == 145.0
    assert g2["notes"] == "Raised target to 145 kg"

    # 3. Close goal (default status: achieved)
    g3 = await call(
        "manage_goal",
        {
            "action": "close",
            "goal_id": goal_id,
        },
    )
    assert g3["status"] == "achieved"
    assert g3["closed_at"] is not None

    # Validation: only metrics that can be computed, and a target to compute against
    new = {"action": "create", "name": "x", "target_value": 1}
    assert "weight_kg" in await call_error("manage_goal", {**new, "metric": "e1rm_kg"})
    assert "no exercise" in await call_error("manage_goal", {**new, "metric": "e1rm:curl"})
    msg = await call_error("manage_goal", {"action": "create", "name": "x", "metric": "steps"})
    assert "target_value is required" in msg

    # Validation: close invalid status
    msg = await call_error(
        "manage_goal",
        {
            "action": "close",
            "goal_id": goal_id,
            "status": "open",
        },
    )
    assert "must be achieved or abandoned" in msg


async def test_send_notification(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. When topic is not configured -> ToolError
    monkeypatch.setattr(get_settings(), "ntfy_topic", None)
    msg = await call_error(
        "send_notification",
        {"title": "Test Title", "body": "Test notification body"},
    )
    assert "notifications are not configured" in msg

    # 2. Configured and mocked HTTP POST
    monkeypatch.setattr(get_settings(), "ntfy_topic", SecretStr("test-secret-topic"))
    sent_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append(request)
        return httpx.Response(200, json={"id": "ntfy-123"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    ntfy.set_client(client)
    try:
        res = await call(
            "send_notification",
            {
                "title": "Nový rekord",
                "body": "New squat PR achieved: 140 kg!",
                "priority": 4,
                "tags": ["trophy", "fitness"],
            },
        )
        assert res["sent"] is True
        assert len(sent_requests) == 1
        sent = json.loads(sent_requests[0].content)
        assert sent == {
            "topic": "test-secret-topic",
            "title": "Nový rekord",
            "message": "New squat PR achieved: 140 kg!",
            "priority": 4,
            "tags": ["trophy", "fitness"],
        }
    finally:
        ntfy.set_client(None)
