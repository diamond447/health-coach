import datetime as dt
import json

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from health_coach.config import Settings, get_settings
from health_coach.db.engine import Role, get_engine
from health_coach.jobs import runner
from health_coach.jobs.quality import check_and_notify
from health_coach.jobs.scheduler import build_scheduler
from health_coach.notify.ntfy import NtfyClient


def test_data_quality_job_only_with_ntfy() -> None:
    assert "data_quality" not in {j.id for j in build_scheduler(Settings()).get_jobs()}
    settings = Settings(ntfy_topic=SecretStr("t"))
    assert "data_quality" in {j.id for j in build_scheduler(settings).get_jobs()}


def test_quality_check_notifies_stale_sources_only(
    owner: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ntfy_topic", SecretStr("topic"))
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=2)
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sync_state (source, data_type, last_success_at, error_count) VALUES "
                "('google_health', 'steps', :old, 0), ('opengym', 'workouts', now(), 0), "
                "('worker', 'derived', NULL, 0), ('google_health', 'steps:backfill', NULL, 0)"
            ),
            {"old": old},
        )
    sent: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    warnings = check_and_notify(get_engine(Role.ingest), NtfyClient(client=client))
    assert any(w.startswith("google_health data is stale") for w in warnings)
    assert not any("opengym" in w or "worker" in w or "backfill" in w for w in warnings)
    assert len(sent) == 1 and sent[0]["title"] == "Data check"


def test_quality_check_mentions_logging_gaps_once_a_week_in_the_set_language(
    owner: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ntfy_topic", SecretStr("topic"))
    monkeypatch.setattr(get_settings(), "notify_lang", "cs")
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sync_state (source, data_type, last_success_at, error_count) "
                "VALUES ('google_health', 'steps', now(), 0)"
            )
        )
        # A week ago on Monday: the check looks at the whole past week, not at this morning.
        conn.execute(
            text(
                "INSERT INTO nutrition_entries (ts, local_date, meal, description, "
                "kcal, protein_g, carbs_g, fat_g, confidence) "
                "VALUES ('2026-10-26 12:00+00', '2026-10-26', 'lunch', 'x', 1, 1, 1, 1, 'exact')"
            )
        )
    sent: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    notifier = NtfyClient(client=httpx.Client(transport=httpx.MockTransport(handler)))
    engine = get_engine(Role.ingest)
    monday = dt.date(2026, 11, 2)
    for days in range(7):
        check_and_notify(engine, notifier, monday + dt.timedelta(days=days))
    assert [message["title"] for message in sent] == ["Kontrola dat"]
    assert "jídlo zapsané v 1 z posledních 7 dní" in sent[0]["message"]


def test_prompts_are_served() -> None:
    import asyncio

    from mcp import Client

    from health_coach.mcp_server.server import create_server

    async def run() -> list[str]:
        async with Client(create_server()) as client:
            prompts = (await client.list_prompts()).prompts
            review = await client.get_prompt("weekly_review", {})
            morning = await client.get_prompt("morning_plan", {})
        assert "write_coach_log" in str(review.messages[0].content)
        assert "send_notification" in str(morning.messages[0].content)
        return [p.name for p in prompts]

    names = {"weekly_review", "morning_plan", "coach_instructions"}
    assert set(asyncio.run(run())) == names


def test_failures_count_in_a_row(owner: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """Jobs that do not mark their own success still end a row of failures."""
    alerts: list[str] = []
    monkeypatch.setattr(runner, "alert", lambda title, body: alerts.append(body))

    def fail() -> None:
        raise RuntimeError("ntfy down")

    def count() -> int | None:
        with owner.connect() as conn:
            return conn.execute(
                text("SELECT error_count FROM sync_state WHERE data_type = 'push'")
            ).scalar()

    runner.run_job("worker", "push", lambda: None)
    assert count() is None
    for _ in range(4):
        runner.run_job("worker", "push", fail)
        runner.run_job("worker", "push", lambda: None)
    assert count() == 0
    assert alerts == []
    for _ in range(2):
        for _ in range(3):
            runner.run_job("worker", "push", fail)
        runner.run_job("worker", "push", lambda: None)
    assert len(alerts) == 2
