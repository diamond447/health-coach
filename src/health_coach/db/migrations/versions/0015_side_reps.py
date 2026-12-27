"""estimated 1RM of per-side sets from one side, none for assistance and body weight

Revision ID: 0015
Revises: 0014

A set of 8 + 8 reps is stored as 16, which is right for the volume. The 1RM estimate took it
as a set of 16 too: over 12 reps it had none, below that it was too high. On an assistance
machine the weight is the help, so its estimate rose as the lifter got weaker. openGym does
both the same way. A pull-up is logged with the added load only, so going from +5 to +7.5 kg
looked like half as strong again; exercises lifting the body have no estimate. The next
openGym sync fills the new column.
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HERE = Path(__file__).parent
REPS = "coalesce(ss.side_reps, ss.reps)"


def _previous() -> str:
    """The v_exercise_e1rm definition of revision 0003, as CREATE OR REPLACE."""
    sql = (HERE / "0003_views.sql").read_text()
    start = sql.index("CREATE VIEW v_exercise_e1rm AS")
    end = sql.index(";", start) + 1
    return sql[start:end].replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1)


def upgrade() -> None:
    op.add_column(
        "strength_sets",
        sa.Column(
            "side_reps",
            sa.Numeric(5, 1),
            comment="Per-side set: reps of the heaviest side; reps is both together",
        ),
    )
    sql = (
        _previous()
        .replace("ss.reps,", f"{REPS} AS reps,")
        .replace("ss.reps = 1", f"{REPS} = 1")
        .replace("ss.reps / 30.0", f"{REPS} / 30.0")
        .replace("AND ss.reps BETWEEN", f"AND {REPS} BETWEEN")
        .replace(
            "WHERE NOT ss.is_warmup",
            "WHERE NOT ss.is_warmup\n"
            "  AND NOT (x.name ~* '\\massist(ed)?\\M' AND 'leverage machine' = ANY(x.equipment))\n"
            "  AND NOT x.equipment && ARRAY['body weight', 'weighted']",
        )
    )
    op.execute(sa.text(sql))


def downgrade() -> None:
    op.execute(_previous())
    op.drop_column("strength_sets", "side_reps")
