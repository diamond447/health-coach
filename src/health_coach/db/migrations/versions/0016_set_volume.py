"""training volume by openGym's rules

Revision ID: 0016
Revises: 0015

Volume was reps x weight of a set. That missed the lighter steps of a drop set, gave both
sides of a per-side set the weight of the heavier one, counted one of two dumbbells when the
weight is logged per dumbbell, and gave a pull-up without a belt no volume at all. The import
now stores what openGym adds up for a set, and v_strength_set adds the part of body weight a
rep moves (openGym's table, lib/bw-load.js). Rows from before the next sync count as before.
"""

import importlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TONNAGE = "round(sum(ss.reps * ss.weight_kg) FILTER (WHERE NOT ss.is_warmup))"
NEW_TONNAGE = "round(sum(ss.volume_kg) FILTER (WHERE NOT ss.is_warmup))"
OLD_SETS = "LEFT JOIN strength_sets ss"
NEW_SETS = "LEFT JOIN v_strength_set ss"

V_STRENGTH_SET = r"""
CREATE VIEW v_strength_set AS
SELECT ss.id, ss.session_id, s.local_date, ss.exercise_id, ss.set_no, ss.reps, ss.weight_kg,
       ss.rir, ss.rpe, ss.is_warmup,
       round(CASE
           WHEN body.kg IS NULL THEN logged.kg
           WHEN kind.assisted
               THEN greatest(0, body.kg * coalesce(ss.volume_reps, ss.reps, 0) - logged.kg)
           ELSE logged.kg + body.kg * coalesce(ss.volume_reps, ss.reps, 0)
       END, 1) AS volume_kg
FROM strength_sets ss
JOIN strength_sessions s ON s.id = ss.session_id
JOIN exercises x ON x.id = ss.exercise_id
CROSS JOIN LATERAL (
    SELECT coalesce(ss.logged_volume_kg, ss.reps * ss.weight_kg, 0)
           * CASE WHEN ss.per_hand AND x.name !~* '\m(one|single)[- ]?(arm|hand|handed)\M'
                  THEN 2 ELSE 1 END AS kg
) logged
CROSS JOIN LATERAL (
    SELECT x.name ~* '\massist(ed)?\M' AND 'leverage machine' = ANY(x.equipment) AS assisted
) kind
CROSS JOIN LATERAL (
    SELECT CASE WHEN kind.assisted THEN regexp_replace(x.name, '\massist(ed)?\M', '', 'gi')
                WHEN x.equipment && ARRAY['body weight', 'weighted', 'suspension trainer', 'rope']
                THEN x.name END AS name
) lift
CROSS JOIN LATERAL (
    SELECT CASE
        WHEN lift.name ~* ('stretch|form check|scapular|\mhold\M|\massist(ed)?\M|\mbench\M'
                           || '|\mfloor\M|\mwall\M|reverse (push|dip)|handstand|\mpike\M') THEN NULL
        WHEN lift.name ~* '\m(pull|chin|muscle)[- ]?ups?\M' THEN 1
        WHEN lift.name ~* '\mdips?\M' THEN 1
        WHEN lift.name ~* 'push[- ]?ups?' AND lift.name ~* '\mknees?\M' THEN 0.49
        WHEN lift.name ~* '\mincline\M.*push[- ]?ups?' THEN 0.41
        WHEN lift.name ~* '\mdecline\M.*push[- ]?ups?' THEN 0.74
        WHEN lift.name ~* 'push[- ]?ups?' THEN 0.64
    END AS part
) share
CROSS JOIN LATERAL (
    SELECT CASE WHEN share.part IS NOT NULL THEN share.part * coalesce(
        (SELECT b.weight_kg FROM body_metrics b
         WHERE b.local_date <= s.local_date AND b.weight_kg IS NOT NULL AND b.deleted_at IS NULL
         ORDER BY b.local_date DESC, b.ts, b.id LIMIT 1),
        (SELECT b.weight_kg FROM body_metrics b
         WHERE b.local_date > s.local_date AND b.weight_kg IS NOT NULL AND b.deleted_at IS NULL
         ORDER BY b.local_date, b.ts, b.id LIMIT 1)
    ) END AS kg
) body;
COMMENT ON VIEW v_strength_set IS
  'Strength sets with their volume: every side and drop, both dumbbells, and the part of body weight a rep of a pull-up, dip or push-up moves.';
GRANT SELECT ON v_strength_set TO coach_ro, coach_rw, ingest, grafana_ro;
"""  # noqa: E501


def _definitions() -> list[str]:
    """v_daily and daily_range() as revision 0014 left them."""
    r0014 = importlib.import_module("health_coach.db.migrations.versions.0014_exercise_once")
    return [sql.replace(r0014.TABLE, "v_exercise\n    WHERE true") for sql in r0014._definitions()]


def upgrade() -> None:
    for column in (
        sa.Column(
            "logged_volume_kg",
            sa.Numeric(9, 2),
            comment="Reps x logged weight, summed over the sides and drops",
        ),
        sa.Column("volume_reps", sa.Numeric(6, 1), comment="Reps of all sides and drops"),
        sa.Column(
            "per_hand",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="The weight is of one of two dumbbells",
        ),
    ):
        op.add_column("strength_sets", column)
    op.execute(V_STRENGTH_SET)
    for sql in _definitions():
        assert sql.count(OLD_TONNAGE) == 1
        assert sql.count(OLD_SETS) == 1
        op.execute(sql.replace(OLD_TONNAGE, NEW_TONNAGE).replace(OLD_SETS, NEW_SETS))


def downgrade() -> None:
    for sql in _definitions():
        op.execute(sql)
    op.execute("DROP VIEW v_strength_set")
    for column in ("per_hand", "volume_reps", "logged_volume_kg"):
        op.drop_column("strength_sets", column)
