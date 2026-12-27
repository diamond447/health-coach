"""Notes the coach gets next to the recovery score.

The score itself (analytics/scores.py) is the only readiness number: the coach and the web
show the same one. It does not know the morning check-in, and one bad signal can hide in it.
The z values are those of the score, where a minus is always worse. A plain mean and spread of
30 days gave others: a week of illness widens the spread, so the week after it hid what the
score saw.
"""


def recovery_notes(
    sleep_min: float | None,
    rhr_z: float | None,
    hrv_z: float | None,
    soreness: int | None,
    energy: int | None,
) -> list[str]:
    """What stands out this morning; empty when nothing does."""
    notes: list[str] = []
    if hrv_z is not None and hrv_z <= -1.0:
        notes.append(f"HRV below the usual range (z {hrv_z:+.1f})")
    if rhr_z is not None and rhr_z <= -1.0:
        notes.append(f"Resting HR above the usual range (z {rhr_z:+.1f})")
    if sleep_min is not None and sleep_min < 390:
        notes.append(f"Slept under 6.5 h ({int(sleep_min)} min)")
    if soreness is not None and soreness >= 4:
        notes.append(f"High soreness in the check-in ({soreness} of 5)")
    if energy is not None and energy <= 2:
        notes.append(f"Low energy in the check-in ({energy} of 5)")
    return notes
