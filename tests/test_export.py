import csv
from pathlib import Path

from sqlalchemy import Engine, text
from typer.testing import CliRunner

from health_coach.cli import app


def test_export_writes_readable_csv(owner: Engine, tmp_path: Path) -> None:
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO nutrition_entries (ts, local_date, meal, description, kcal,"
                " protein_g, carbs_g, fat_g, confidence, deleted_at) VALUES"
                " ('2026-12-24T12:00Z', '2026-12-24', 'lunch', 'Kapr, \"smažený\"', 450, 30, 20,"
                "  25, 'exact', NULL),"
                " ('2026-12-24T13:00Z', '2026-12-24', 'lunch', 'deleted', 1, 1, 1, 1, 'exact',"
                "  now())"
            )
        )
    target = tmp_path / "new" / "export"
    result = CliRunner().invoke(app, ["export", str(target)])
    assert result.exit_code == 0, result.output
    assert "nutrition.csv: 1 rows" in result.output

    with (target / "nutrition.csv").open(newline="", encoding="utf-8") as file:
        [row] = csv.DictReader(file)
    assert row["description"] == 'Kapr, "smažený"'
    assert row["ts"] == "2026-12-24 13:00:00+01"
    assert (target / "daily.csv").read_text().startswith("local_date,steps,")
    assert (target / "coach_log.csv").read_text().count("\n") == 1  # empty, but with a header
