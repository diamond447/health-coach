"""Habit and behaviour journaling constants and definitions."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from sqlalchemy import Connection, text

BEHAVIOR_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

# The web app can show, log and remove entries for today and this many days back.
WEB_LOG_WINDOW_DAYS = 14

# Behavior and what its name or amount does not say; the coach's tools show both.
KNOWN_BEHAVIORS: tuple[tuple[str, str], ...] = (
    ("alcohol", "amount = standard drinks"),
    ("caffeine_late", "after 14:00"),
    ("late_meal", "less than 2 hours before bed"),
    ("screen_in_bed", ""),
    ("sauna", ""),
    ("cold_exposure", ""),
    ("stretching", ""),
    ("meditation", ""),
    ("reading", "before sleep"),
    ("nap", ""),
    ("high_stress", ""),
    ("illness", ""),
    ("travel", ""),
    ("sex", ""),
    ("magnesium", "before bed"),
    ("none", "none of the habits that evening, so it counts as a day without them"),
)

BEHAVIOR_LABELS: dict[str, str] = {
    "alcohol": "Alkohol",
    "sauna": "Sauna",
    "caffeine_late": "Kofein po 14:00",
    "late_meal": "Jídlo < 2 h před spaním",
    "screen_in_bed": "Mobil v posteli",
    "stretching": "Strečink večer",
    "meditation": "Meditace",
    "cold_exposure": "Chladová terapie",
    "reading": "Čtení místo mobilu",
    "nap": "Zdřímnutí",
    "high_stress": "Vysoký stres",
    "illness": "Nemoc",
    "travel": "Cestování",
    "sex": "Sex",
    "magnesium": "Hořčík večer",
    "none": "Nic z toho",
}

# Ordered list of tappable habits for the PWA journal screen
JOURNAL_OPTIONS: list[dict[str, Any]] = [
    {"behavior": "alcohol", "name": BEHAVIOR_LABELS["alcohol"], "unit": "nápoje"},
    {"behavior": "caffeine_late", "name": BEHAVIOR_LABELS["caffeine_late"], "unit": "šálky"},
    {"behavior": "late_meal", "name": BEHAVIOR_LABELS["late_meal"], "unit": None},
    {"behavior": "screen_in_bed", "name": BEHAVIOR_LABELS["screen_in_bed"], "unit": None},
    {"behavior": "high_stress", "name": BEHAVIOR_LABELS["high_stress"], "unit": None},
    {"behavior": "sauna", "name": BEHAVIOR_LABELS["sauna"], "unit": None},
    {"behavior": "stretching", "name": BEHAVIOR_LABELS["stretching"], "unit": None},
    {"behavior": "reading", "name": BEHAVIOR_LABELS["reading"], "unit": None},
    {"behavior": "meditation", "name": BEHAVIOR_LABELS["meditation"], "unit": None},
    {"behavior": "magnesium", "name": BEHAVIOR_LABELS["magnesium"], "unit": None},
    {"behavior": "cold_exposure", "name": BEHAVIOR_LABELS["cold_exposure"], "unit": None},
    {"behavior": "nap", "name": BEHAVIOR_LABELS["nap"], "unit": None},
    {"behavior": "travel", "name": BEHAVIOR_LABELS["travel"], "unit": None},
    {"behavior": "illness", "name": BEHAVIOR_LABELS["illness"], "unit": None},
    {"behavior": "sex", "name": BEHAVIOR_LABELS["sex"], "unit": None},
    {"behavior": "none", "name": BEHAVIOR_LABELS["none"], "unit": None},
]


def drop_contradicted_nothing(conn: Connection, day: dt.date) -> None:
    """Remove the day's "none" once the day has a habit, whichever was logged first."""
    conn.execute(
        text(
            "UPDATE journal_entries n SET deleted_at = now(), updated_at = now() "
            "WHERE n.local_date = :d AND n.behavior = 'none' AND n.deleted_at IS NULL "
            "AND EXISTS (SELECT 1 FROM journal_entries h WHERE h.local_date = n.local_date "
            "AND h.behavior <> 'none' AND h.deleted_at IS NULL)"
        ),
        {"d": day},
    )
