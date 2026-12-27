"""Group: habit/behaviour journaling, sleep settings and the scoring profile."""

import datetime as dt
import json
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from health_coach.analytics.journal import compute_journal_insights
from health_coach.config import get_settings
from health_coach.db.engine import Role, get_engine
from health_coach.journal import BEHAVIOR_RE, KNOWN_BEHAVIORS, drop_contradicted_nothing
from health_coach.mcp_server.common import (
    READ,
    UPSERT,
    add_tool,
    check_day,
    date_range,
    jsonable,
    tabular,
    today,
)
from health_coach.profile import (
    HR_MAX_RANGE,
    MIN_BIRTH_YEAR,
    load_profile,
    valid_birth_year,
)

SettingKey = Literal["hr_max", "birth_year", "sex", "sleep_need_base_min", "alarm_time"]


class JournalEntryItem(BaseModel):
    behavior: str
    amount: Annotated[float | None, Field(ge=0, le=9999.99)] = None
    note: str | None = None


def log_journal(
    entries: Annotated[
        list[JournalEntryItem],
        Field(
            description="Known behaviors: "
            + ", ".join(f"{k} ({desc})" if desc else k for k, desc in KNOWN_BEHAVIORS)
            + ". Others in snake_case are allowed."
        ),
    ],
    date: Annotated[
        dt.date | None,
        Field(description="Day of the evening; default yesterday"),
    ] = None,
) -> dict[str, Any]:
    """Log or update evening habits of a day; returns all entries of that day."""
    if not entries:
        raise ToolError("entries list cannot be empty")

    validated_items: list[tuple[str, Decimal | None, str | None]] = []
    for e in entries:
        b = e.behavior.strip()
        if not BEHAVIOR_RE.match(b):
            raise ToolError(f"invalid behavior key {b!r}: must match ^[a-z][a-z0-9_]{{1,39}}$")
        amt = Decimal(str(e.amount)) if e.amount is not None else None
        n = e.note.strip() if e.note else None
        validated_items.append((b, amt, n))

    target_date = date or (today() - dt.timedelta(days=1))
    note = check_day(target_date)

    with get_engine(Role.rw).begin() as conn:
        for b, amt, n in validated_items:
            conn.execute(
                text(
                    "INSERT INTO journal_entries (local_date, behavior, amount, note, source) "
                    "VALUES (:ld, :b, :amt, :note, 'chat') "
                    "ON CONFLICT (local_date, behavior) WHERE deleted_at IS NULL DO UPDATE SET "
                    "amount = EXCLUDED.amount, "
                    "note = EXCLUDED.note, "
                    "updated_at = now()"
                ),
                {"ld": target_date, "b": b, "amt": amt, "note": n},
            )
        drop_contradicted_nothing(conn, target_date)

        rows = conn.execute(
            text(
                "SELECT id, local_date, behavior, amount, note, source, created_at, updated_at "
                "FROM journal_entries "
                "WHERE local_date = :ld AND deleted_at IS NULL "
                "ORDER BY id"
            ),
            {"ld": target_date},
        ).all()

    return {
        "local_date": jsonable(target_date),
        "entries": [{k: jsonable(v) for k, v in r._mapping.items()} for r in rows],
        **note,
    }


def get_journal(
    start: dt.date | None = None,
    end: dt.date | None = None,
) -> dict[str, Any]:
    """Logged habits; default last 14 days."""
    s, e = date_range(start, end, default_days=14)
    with get_engine(Role.ro).connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, local_date, behavior, amount, note "
                "FROM journal_entries "
                "WHERE local_date BETWEEN :s AND :e AND deleted_at IS NULL "
                "ORDER BY local_date, id"
            ),
            {"s": s, "e": e},
        ).all()
    return {
        "start": jsonable(s),
        "end": jsonable(e),
        **tabular(rows, ["id", "local_date", "behavior", "amount", "note"]),
    }


def get_journal_insights(
    days: Annotated[
        int,
        Field(
            ge=7,
            le=365,
        ),
    ] = 60,
) -> dict[str, Any]:
    """Recovery on the day after a habit against days without it, in percentage points.

    Only habits with at least 5 days of each are compared, the rest is under insufficient.
    Unlogged days do not count as without. Present a difference as an effect only when `clear`
    is true: otherwise it is within `margin_pp`, what chance alone gives.
    """
    current_today = today()
    start_date = current_today - dt.timedelta(days=days)

    with get_engine(Role.ro).connect() as conn:
        entry_rows = conn.execute(
            text(
                "SELECT local_date, behavior FROM journal_entries "
                "WHERE local_date >= :s AND local_date < :today AND deleted_at IS NULL "
                "ORDER BY local_date"
            ),
            {"s": start_date, "today": current_today},
        ).all()
        score_rows = conn.execute(
            text(
                "SELECT local_date, recovery FROM daily_scores "
                "WHERE local_date > :s AND local_date <= :today AND recovery IS NOT NULL"
            ),
            {"s": start_date, "today": current_today},
        ).all()

    recovery_by_date = {r.local_date: r.recovery for r in score_rows}
    res = compute_journal_insights(entry_rows, recovery_by_date)
    data = res.to_dict()

    return {
        "days": days,
        "start": jsonable(start_date),
        "end": jsonable(current_today - dt.timedelta(days=1)),
        "logged_days": len(set(r.local_date for r in entry_rows)),
        "insights": data["insights"],
        "insufficient": data["insufficient"],
    }


def set_profile(
    hr_max: Annotated[
        int | None,
        Field(ge=HR_MAX_RANGE[0], le=HR_MAX_RANGE[1], description="Measured maximum, bpm"),
    ] = None,
    birth_year: Annotated[int | None, Field(ge=MIN_BIRTH_YEAR)] = None,
    sex: Annotated[
        Literal["male", "female"] | None,
        Field(description="Biological sex, for strain and healthspan"),
    ] = None,
    sleep_need_base_min: Annotated[
        int | None, Field(ge=360, le=600, description="Baseline sleep need, minutes")
    ] = None,
    alarm_time: Annotated[
        str | None,
        Field(
            pattern=r"^([01]?[0-9]|2[0-3]):[0-5][0-9]$",
            description="Fixed wake-up time, HH:MM; without it the usual one is used",
        ),
    ] = None,
    clear: Annotated[
        list[SettingKey] | None, Field(description="Settings to put back to the default")
    ] = None,
) -> dict[str, Any]:
    """Store what the scores are computed with; the current values are `profile` in the snapshot.

    They apply from the next refresh of the scores: yesterday and today within 30 minutes,
    the past year the next night.
    """
    values: dict[str, Any] = {
        "hr_max": hr_max,
        "birth_year": birth_year,
        "sex": sex,
        "sleep_need_base_min": sleep_need_base_min,
        "alarm_time": alarm_time.zfill(5) if alarm_time else None,
    }
    to_clear: set[str] = set(clear or [])
    if all(v is None for v in values.values()) and not to_clear:
        raise ToolError("specify at least one setting to store or clear")
    if overlap := sorted(k for k in to_clear if values[k] is not None):
        raise ToolError(f"cannot set and clear the same key: {', '.join(overlap)}")
    if birth_year is not None and valid_birth_year(birth_year, today().year) is None:
        raise ToolError(f"birth_year must be between {MIN_BIRTH_YEAR} and {today().year}")

    with get_engine(Role.rw).begin() as conn:
        for key, value in values.items():
            if value is not None:
                conn.execute(
                    text(
                        "INSERT INTO app_settings (key, value, updated_at) "
                        "VALUES (:key, CAST(:val AS jsonb), now()) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"
                    ),
                    {"key": key, "val": json.dumps(value)},
                )
        if to_clear:
            conn.execute(
                text("DELETE FROM app_settings WHERE key = ANY(:keys)"),
                {"keys": sorted(to_clear)},
            )
        return scoring_settings(conn)


def scoring_settings(conn: Connection) -> dict[str, Any]:
    """Profile and sleep settings the scores use, also part of get_context_snapshot."""
    stored = {
        r.key: r.value
        for r in conn.execute(
            text(
                "SELECT key, value FROM app_settings "
                "WHERE key IN ('sleep_need_base_min', 'alarm_time')"
            )
        )
    }
    profile = load_profile(conn)
    year = today().year
    if profile.hr_max is not None:
        hr_max_source = "measured"
    elif profile.birth_year is not None:
        hr_max_source = "estimated from age (Tanaka)"
    else:
        hr_max_source = "default"
    return {
        "hr_max": profile.effective_hr_max(year),
        "hr_max_source": hr_max_source,
        "birth_year": profile.birth_year,
        "age": profile.age(year),
        "sex": profile.sex,
        "sleep_need_base_min": (
            stored.get("sleep_need_base_min") or get_settings().sleep_need_base_min
        ),
        "alarm_time": stored.get("alarm_time"),
    }


def register(server: MCPServer) -> None:
    add_tool(server, log_journal, UPSERT)
    add_tool(server, get_journal, READ)
    add_tool(server, get_journal_insights, READ)
    add_tool(server, set_profile, UPSERT)
