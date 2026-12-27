"""Adaptive TDEE estimation from caloric intake and weight trend change."""

import datetime as dt
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, text

CALORIES_PER_KG_FAT = 7700.0
WINDOW_DAYS = 21

# A day under half of the median logged day is taken as not fully logged (say only
# breakfast) and left out: three such days in 21 pulled the estimate down by 290 kcal.
PARTIAL_DAY_RATIO = 0.5

# The weight trend lags about 9 days, so for a month after a change of intake it still
# shows the old one: 500 kcal less pulls the estimate down by up to 200 kcal. The water
# that moves with the diet pushes the other way, so this is reported, not corrected.
INTAKE_CHANGE_KCAL = 200.0
# Two standard errors with an unchanged intake, daily weigh-ins, 0.6 kg of noise and
# WINDOW_DAYS; a shorter window has more.
MARGIN_KCAL = 200.0


def complete_days(daily_kcals: Sequence[float]) -> list[float]:
    """The logged days without the partly logged ones (PARTIAL_DAY_RATIO)."""
    threshold = PARTIAL_DAY_RATIO * statistics.median(daily_kcals or [0.0])
    return [kcal for kcal in daily_kcals if kcal >= threshold]


@dataclass(frozen=True)
class TdeeResult:
    avg_intake: float | None
    trend_change_kg: float | None
    tdee: float | None
    confidence: str  # "high", "medium", "low", "none"
    logged_days: int  # without partial_days
    weigh_ins: int
    partial_days: int = 0
    # Mean intake of the window against the window before it; None without enough days there
    intake_change: float | None = None
    margin: float | None = None  # the real value is within tdee +- margin


def calculate_tdee(
    window_days: int,
    logged_daily_kcals: Sequence[float],
    start_trend_kg: float | None,
    end_trend_kg: float | None,
    weigh_ins: int,
    previous_daily_kcals: Sequence[float] = (),
) -> TdeeResult:
    """Calculate adaptive TDEE over a window.

    tdee = avg_intake - trend_change_kg * 7700 / window_days

    Partly logged days (PARTIAL_DAY_RATIO) count neither in the intake nor as logged.

    Confidence rules:
    - "none" if logged_days < 7 or weigh_ins < 4 (tdee null)
    - "high" if logged_days >= 0.85 * window and weigh_ins >= 0.5 * window
    - "medium" if logged_days >= 0.7 * window and weigh_ins >= 0.3 * window
    - else "low"
    - at most "medium" when the window before has too few logged days to compare with, and
      "low" when the intake moved by more than INTAKE_CHANGE_KCAL since then
    """
    complete = complete_days(logged_daily_kcals)
    partial_days = len(logged_daily_kcals) - len(complete)
    logged_days = len(complete)
    avg_intake = round(sum(complete) / logged_days, 1) if logged_days > 0 else None

    previous = complete_days(previous_daily_kcals)
    intake_change = (
        round(avg_intake - sum(previous) / len(previous), 1)
        if avg_intake is not None and len(previous) >= 7
        else None
    )

    trend_change_kg = (
        round(end_trend_kg - start_trend_kg, 2)
        if (start_trend_kg is not None and end_trend_kg is not None)
        else None
    )

    if logged_days < 7 or weigh_ins < 4 or start_trend_kg is None or end_trend_kg is None:
        return TdeeResult(
            avg_intake=avg_intake,
            trend_change_kg=trend_change_kg,
            tdee=None,
            confidence="none",
            logged_days=logged_days,
            weigh_ins=weigh_ins,
            partial_days=partial_days,
            intake_change=intake_change,
        )

    if logged_days >= 0.85 * window_days and weigh_ins >= 0.5 * window_days:
        confidence = "high"
    elif logged_days >= 0.7 * window_days and weigh_ins >= 0.3 * window_days:
        confidence = "medium"
    else:
        confidence = "low"
    if intake_change is None and confidence == "high":
        confidence = "medium"
    elif intake_change is not None and abs(intake_change) > INTAKE_CHANGE_KCAL:
        confidence = "low"

    assert avg_intake is not None and trend_change_kg is not None
    tdee = avg_intake - (trend_change_kg * CALORIES_PER_KG_FAT / window_days)

    return TdeeResult(
        avg_intake=avg_intake,
        trend_change_kg=trend_change_kg,
        tdee=round(tdee, 1),
        confidence=confidence,
        logged_days=logged_days,
        weigh_ins=weigh_ins,
        partial_days=partial_days,
        intake_change=intake_change,
        margin=round(MARGIN_KCAL * WINDOW_DAYS / window_days + abs(intake_change or 0.0) / 2, 1),
    )


def estimate_from_db(
    conn: Connection, day: dt.date, window_days: int = WINDOW_DAYS
) -> tuple[TdeeResult, dt.date, dt.date]:
    """Estimate for the window of `window_days` days ending the day before `day`.

    The trend change is measured from the evening before the window (latest trend on or
    before start - 1) to its last day, so it spans exactly `window_days` days.
    """
    end = day - dt.timedelta(days=1)
    start = end - dt.timedelta(days=window_days - 1)
    kcals_sql = text(
        "SELECT kcal FROM v_nutrition_daily WHERE local_date BETWEEN :s AND :e AND kcal IS NOT NULL"
    )
    before = {"s": start - dt.timedelta(days=window_days), "e": start - dt.timedelta(days=1)}
    kcals = [float(k) for k in conn.execute(kcals_sql, {"s": start, "e": end}).scalars()]
    previous_kcals = [float(k) for k in conn.execute(kcals_sql, before).scalars()]
    trend_sql = text(
        "SELECT trend_kg FROM v_weight_trend WHERE local_date <= :d "
        "ORDER BY local_date DESC LIMIT 1"
    )
    end_trend = conn.execute(trend_sql, {"d": end}).scalar()
    start_trend = conn.execute(trend_sql, {"d": start - dt.timedelta(days=1)}).scalar()
    weigh_ins = conn.execute(
        text(
            "SELECT count(*) FROM v_body_daily "
            "WHERE weight_kg IS NOT NULL AND local_date BETWEEN :s AND :e"
        ),
        {"s": start, "e": end},
    ).scalar_one()
    result = calculate_tdee(
        window_days=window_days,
        logged_daily_kcals=kcals,
        start_trend_kg=float(start_trend) if start_trend is not None else None,
        end_trend_kg=float(end_trend) if end_trend is not None else None,
        weigh_ins=weigh_ins,
        previous_daily_kcals=previous_kcals,
    )
    return result, start, end
