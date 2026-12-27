"""Daily data-quality check: stale or failing syncs and logging gaps go to the phone."""

import datetime as dt
import logging

from sqlalchemy import Engine

from health_coach.config import get_settings
from health_coach.mcp_server import quality
from health_coach.mcp_server.common import today
from health_coach.notify.ntfy import NtfyClient

log = logging.getLogger(__name__)

TITLES = {"en": "Data check", "cs": "Kontrola dat"}
MONDAY = 0


def collect(engine: Engine, day: dt.date, lang: str) -> list[str]:
    """A broken sync is worth a message every day. Gaps in what a person logs are not: the
    same reminder every morning teaches them to swipe both away, so those come on Mondays."""
    with engine.connect() as conn:
        warnings = quality.sync_warnings(conn, lang)
        if day.weekday() == MONDAY:
            # The week up to Sunday: nothing is logged yet on Monday morning.
            warnings += quality.logging_warnings(conn, day - dt.timedelta(days=1), lang)
    return warnings


def check_and_notify(
    engine: Engine, notifier: NtfyClient | None = None, day: dt.date | None = None
) -> list[str]:
    lang = get_settings().notify_lang
    warnings = collect(engine, day or today(), lang)
    if warnings:
        log.warning("data quality: %s", warnings)
        (notifier or NtfyClient()).send(
            TITLES[lang],
            "\n".join(f"- {w}" for w in warnings),
            priority=3,
            tags=["warning"],
        )
    return warnings
