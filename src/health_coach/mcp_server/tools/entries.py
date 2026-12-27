"""Group 4 (logging): food library, meals, body metrics, check-ins, manual sessions."""

import datetime as dt
import enum
import json
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from health_coach.config import get_settings
from health_coach.db.engine import Role, get_engine
from health_coach.db.models import Confidence, Meal
from health_coach.ingest.openfoodfacts import OpenFoodFactsClient
from health_coach.mcp_server.common import (
    DATA_NOTE,
    DESTRUCTIVE,
    READ_EXTERNAL,
    UPSERT,
    WRITE,
    add_tool,
    check_day,
    jsonable,
    rnd,
    tabular,
    today,
)

# A larger step from the recent average is taken for a typing mistake.
MAX_WEIGHT_CHANGE = 0.05

FOOD_COLUMNS = [
    "id",
    "source",
    "name",
    "brand",
    "barcode",
    "kcal_100g",
    "protein_100g",
    "carbs_100g",
    "fat_100g",
    "fiber_100g",
    "default_serving_g",
    "micros_100g",
]


class MealItem(BaseModel):
    food_id: int | None = None
    description: str | None = None
    grams: Annotated[float | None, Field(ge=0)] = None
    kcal: Annotated[float | None, Field(ge=0)] = None
    protein_g: Annotated[float | None, Field(ge=0)] = None
    carbs_g: Annotated[float | None, Field(ge=0)] = None
    fat_g: Annotated[float | None, Field(ge=0)] = None
    fiber_g: Annotated[float | None, Field(ge=0)] = None


def search_food(
    query: str | None = None,
    barcode: Annotated[str | None, Field(description="EAN/UPC")] = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> dict[str, Any]:
    """Find foods in the personal library, then in Open Food Facts. Values are per 100 g."""
    if not query and not barcode:
        raise ToolError("either query or barcode must be provided")

    personal_matches: list[dict[str, Any]] = []
    with get_engine(Role.rw).connect() as conn:
        if barcode:
            rows = conn.execute(
                text(
                    f"SELECT {', '.join(FOOD_COLUMNS)} FROM foods "  # noqa: S608
                    "WHERE deleted_at IS NULL AND barcode = :barcode LIMIT :limit"
                ),
                {"barcode": barcode, "limit": limit},
            ).all()
        else:
            rows = conn.execute(
                text(
                    f"SELECT {', '.join(FOOD_COLUMNS)} FROM foods "  # noqa: S608
                    "WHERE deleted_at IS NULL AND name ILIKE :pat LIMIT :limit"
                ),
                {"pat": f"%{query}%", "limit": limit},
            ).all()
        personal_matches = [{k: jsonable(v) for k, v in r._mapping.items()} for r in rows]

    off_matches: list[dict[str, Any]] = []
    warnings: list[str] = []
    remaining = limit - len(personal_matches)

    if remaining > 0:
        off_client = OpenFoodFactsClient()
        try:
            if barcode:
                off_matches = off_client.search_by_barcode(barcode)
            elif query:
                off_matches = off_client.search_by_text(query, limit=remaining)
        except Exception as exc:
            warnings.append(f"Open Food Facts lookup failed: {exc}")

    all_rows = (personal_matches + off_matches)[:limit]
    res = tabular(all_rows, columns=FOOD_COLUMNS)
    res["note"] = DATA_NOTE
    if warnings:
        res["warnings"] = warnings
    return res


def save_food(
    name: str,
    kcal_100g: Annotated[float, Field(ge=0, le=950)],
    protein_100g: Annotated[float, Field(ge=0, le=100)],
    carbs_100g: Annotated[float, Field(ge=0, le=100)],
    fat_100g: Annotated[float, Field(ge=0, le=100)],
    fiber_100g: Annotated[float | None, Field(ge=0, le=100)] = None,
    brand: str | None = None,
    barcode: Annotated[str | None, Field(description="EAN/UPC")] = None,
    default_serving_g: Annotated[float | None, Field(gt=0)] = None,
    source: Literal["custom", "openfoodfacts"] = "custom",
    external_id: Annotated[str | None, Field(description="Open Food Facts code")] = None,
    micros_100g: Annotated[
        dict[str, float] | None,
        Field(description="Grams per 100 g, e.g. {'sodium': 0.5, 'vitamin_c': 0.08}"),
    ] = None,
    food_id: Annotated[
        int | None,
        Field(description="Correct this food instead; replaces all its values"),
    ] = None,
) -> dict[str, Any]:
    """Add a food to the personal library or correct one. Meals logged earlier keep their values."""
    if not name.strip():
        raise ToolError("food name cannot be empty")
    if kcal_100g < 0 or kcal_100g > 950:
        raise ToolError("kcal_100g must be between 0 and 950")
    if protein_100g < 0 or carbs_100g < 0 or fat_100g < 0:
        raise ToolError("macros cannot be negative")
    if protein_100g + carbs_100g + fat_100g > 100:
        raise ToolError(
            f"sum of protein ({protein_100g}g), carbs ({carbs_100g}g) and fat ({fat_100g}g) "
            "exceeds 100 g per 100 g"
        )
    if fiber_100g is not None and fiber_100g < 0:
        raise ToolError("fiber cannot be negative")

    # A correction keeps where the food came from, so a sync still recognises it.
    sql = (
        "UPDATE foods SET name = :name, brand = :brand, barcode = :barcode, "
        "kcal_100g = :kcal_100g, protein_100g = :protein_100g, carbs_100g = :carbs_100g, "
        "fat_100g = :fat_100g, fiber_100g = :fiber_100g, "
        "default_serving_g = :default_serving_g, micros_100g = CAST(:micros_100g AS jsonb) "
        "WHERE id = :food_id AND deleted_at IS NULL RETURNING id"
        if food_id is not None
        else "INSERT INTO foods (name, brand, barcode, kcal_100g, protein_100g, carbs_100g, "
        "fat_100g, fiber_100g, default_serving_g, source, external_id, micros_100g) "
        "VALUES (:name, :brand, :barcode, :kcal_100g, :protein_100g, :carbs_100g, "
        ":fat_100g, :fiber_100g, :default_serving_g, :source, :external_id, "
        "CAST(:micros_100g AS jsonb)) RETURNING id"
    )
    with get_engine(Role.rw).begin() as conn:
        row = conn.execute(
            text(sql),
            {
                "food_id": food_id,
                "name": name.strip(),
                "brand": brand.strip() if brand else None,
                "barcode": barcode.strip() if barcode else None,
                "kcal_100g": kcal_100g,
                "protein_100g": protein_100g,
                "carbs_100g": carbs_100g,
                "fat_100g": fat_100g,
                "fiber_100g": fiber_100g,
                "default_serving_g": default_serving_g,
                "source": source,
                "external_id": external_id,
                "micros_100g": json.dumps(micros_100g) if micros_100g else None,
            },
        ).first()
    if row is None:
        raise ToolError(f"food id {food_id} not found")
    return {"id": row.id}


def _resolve_ts_and_date(ts: dt.datetime | None) -> tuple[dt.datetime, dt.date]:
    tz = get_settings().tz
    if ts is None:
        utc_ts = dt.datetime.now(dt.UTC)
    elif ts.tzinfo is None:
        utc_ts = ts.replace(tzinfo=tz).astimezone(dt.UTC)
    else:
        utc_ts = ts.astimezone(dt.UTC)
    local_date = utc_ts.astimezone(tz).date()
    return utc_ts, local_date


def log_meal(
    meal: Meal,
    items: list[MealItem] | None = None,
    repeat_entry_ids: Annotated[
        list[int] | None,
        Field(description="Earlier entries to repeat into this meal"),
    ] = None,
    ts: Annotated[dt.datetime | None, Field(description="Default now")] = None,
    confidence: Confidence = Confidence.estimated,
) -> dict[str, Any]:
    """Log a meal from items or by repeating entries; returns entry IDs and the day's totals.

    `possible_duplicate_of` lists the same items stored a moment ago: after a repeated call
    delete the new ones, unless the user ate the same twice.
    """
    if not items and not repeat_entry_ids:
        raise ToolError("either items or repeat_entry_ids must be provided")

    meal_val = meal.value if hasattr(meal, "value") else str(meal)
    conf_val = confidence.value if hasattr(confidence, "value") else str(confidence)
    utc_ts, local_date = _resolve_ts_and_date(ts)
    note = check_day(local_date)

    inserted_ids: list[int] = []

    with get_engine(Role.rw).begin() as conn:
        # 1. Process new items
        for item in items or []:
            if item.food_id is not None:
                food = conn.execute(
                    text(
                        "SELECT id, name, kcal_100g, protein_100g, carbs_100g, fat_100g, "
                        "fiber_100g, default_serving_g, micros_100g FROM foods "
                        "WHERE id = :id AND deleted_at IS NULL"
                    ),
                    {"id": item.food_id},
                ).first()
                if food is None:
                    raise ToolError(f"food id {item.food_id} not found")

                grams = item.grams
                if grams is None:
                    if food.default_serving_g is not None:
                        grams = float(food.default_serving_g)
                    else:
                        raise ToolError(
                            f"grams required for food '{food.name}' (id {item.food_id})"
                        )

                ratio = grams / 100.0
                desc = item.description or food.name
                kcal = (
                    item.kcal if item.kcal is not None else round(float(food.kcal_100g) * ratio, 1)
                )
                protein_g = (
                    item.protein_g
                    if item.protein_g is not None
                    else round(float(food.protein_100g) * ratio, 1)
                )
                carbs_g = (
                    item.carbs_g
                    if item.carbs_g is not None
                    else round(float(food.carbs_100g) * ratio, 1)
                )
                fat_g = (
                    item.fat_g if item.fat_g is not None else round(float(food.fat_100g) * ratio, 1)
                )
                fiber_g = (
                    item.fiber_g
                    if item.fiber_g is not None
                    else (
                        round(float(food.fiber_100g) * ratio, 1)
                        if food.fiber_100g is not None
                        else None
                    )
                )
                food_id = food.id
                food_micros = food.micros_100g
                item_micros = (
                    {
                        k: round(float(v) * ratio, 8)
                        for k, v in food_micros.items()
                        if v is not None and float(v) > 0
                    }
                    if food_micros and isinstance(food_micros, dict)
                    else None
                )
            else:
                if not item.description or not item.description.strip():
                    raise ToolError("description required when food_id is not provided")
                if (
                    item.kcal is None
                    or item.protein_g is None
                    or item.carbs_g is None
                    or item.fat_g is None
                ):
                    raise ToolError(
                        "kcal, protein_g, carbs_g and fat_g are required when food_id "
                        "is not provided"
                    )
                desc = item.description.strip()
                grams = item.grams
                kcal = item.kcal
                protein_g = item.protein_g
                carbs_g = item.carbs_g
                fat_g = item.fat_g
                fiber_g = item.fiber_g
                food_id = None
                item_micros = None

            row = conn.execute(
                text(
                    "INSERT INTO nutrition_entries (ts, local_date, meal, food_id, description, "
                    "grams, kcal, protein_g, carbs_g, fat_g, fiber_g, confidence, source, micros) "
                    "VALUES (:ts, :ld, :meal, :food_id, :desc, :grams, :kcal, :prot, :carbs, "
                    ":fat, :fiber, :conf, 'chat', CAST(:micros AS jsonb)) RETURNING id"
                ),
                {
                    "ts": utc_ts,
                    "ld": local_date,
                    "meal": meal_val,
                    "food_id": food_id,
                    "desc": desc,
                    "grams": grams,
                    "kcal": kcal,
                    "prot": protein_g,
                    "carbs": carbs_g,
                    "fat": fat_g,
                    "fiber": fiber_g,
                    "conf": conf_val,
                    "micros": json.dumps(item_micros) if item_micros else None,
                },
            ).one()
            inserted_ids.append(row.id)

        # 2. Process repeat entries
        if repeat_entry_ids:
            repeats = conn.execute(
                text(
                    "SELECT id, food_id, description, grams, kcal, protein_g, carbs_g, "
                    "fat_g, fiber_g, micros FROM nutrition_entries "
                    "WHERE id = ANY(:ids) AND deleted_at IS NULL"
                ),
                {"ids": repeat_entry_ids},
            ).all()
            found_by_id = {r.id: r for r in repeats}
            for rep_id in repeat_entry_ids:
                if rep_id not in found_by_id:
                    raise ToolError(f"nutrition entry {rep_id} not found")
                orig = found_by_id[rep_id]
                row = conn.execute(
                    text(
                        "INSERT INTO nutrition_entries (ts, local_date, meal, food_id, "
                        "description, grams, kcal, protein_g, carbs_g, fat_g, fiber_g, "
                        "confidence, source, micros) "
                        "VALUES (:ts, :ld, :meal, :food_id, :desc, :grams, :kcal, :prot, "
                        ":carbs, :fat, :fiber, :conf, 'chat', CAST(:micros AS jsonb)) RETURNING id"
                    ),
                    {
                        "ts": utc_ts,
                        "ld": local_date,
                        "meal": meal_val,
                        "food_id": orig.food_id,
                        "desc": orig.description,
                        "grams": orig.grams,
                        "kcal": orig.kcal,
                        "prot": orig.protein_g,
                        "carbs": orig.carbs_g,
                        "fat": orig.fat_g,
                        "fiber": orig.fiber_g,
                        "conf": conf_val,
                        "micros": json.dumps(orig.micros) if orig.micros else None,
                    },
                ).one()
                inserted_ids.append(row.id)

        earlier = conn.execute(
            text(
                "SELECT new.id AS new_id, old.id AS old_id "
                "FROM nutrition_entries new JOIN nutrition_entries old "
                "  ON old.local_date = new.local_date AND old.meal = new.meal "
                "  AND old.description = new.description AND old.kcal = new.kcal "
                "  AND old.grams IS NOT DISTINCT FROM new.grams "
                "WHERE new.id = ANY(:ids) AND old.id <> ALL(:ids) AND old.source = 'chat' "
                "  AND old.deleted_at IS NULL "
                "  AND old.created_at > now() - interval '10 minutes'"
            ),
            {"ids": inserted_ids},
        ).all()
        repeated = {new for new, _old in earlier} == set(inserted_ids)

        daily_row = conn.execute(
            text("SELECT * FROM v_nutrition_daily WHERE local_date = :ld"), {"ld": local_date}
        ).first()

    return {
        "entry_ids": inserted_ids,
        **({"possible_duplicate_of": sorted({old for _new, old in earlier})} if repeated else {}),
        "daily_totals": {k: jsonable(v) for k, v in daily_row._mapping.items()}
        if daily_row
        else None,
        **note,
    }


def _refuse_synced(source: str, kind: str, entry_id: int) -> None:
    """The next sync would put the entry back as the other side has it."""
    app = {"google_health": "the Google Health app", "opengym": "openGym"}.get(source)
    if app:
        raise ToolError(f"{kind} entry {entry_id} is synced: change or delete it in {app}")


def update_nutrition_entry(
    entry_id: int,
    grams: Annotated[
        float | None,
        Field(ge=0, description="Rescales the macros"),
    ] = None,
    kcal: Annotated[float | None, Field(ge=0)] = None,
    protein_g: Annotated[float | None, Field(ge=0)] = None,
    carbs_g: Annotated[float | None, Field(ge=0)] = None,
    fat_g: Annotated[float | None, Field(ge=0)] = None,
    fiber_g: Annotated[float | None, Field(ge=0)] = None,
    meal: Meal | None = None,
    description: str | None = None,
    ts: dt.datetime | None = None,
) -> dict[str, Any]:
    """Change a meal entry logged in the chat (not one synced from Google Health)."""
    with get_engine(Role.rw).begin() as conn:
        existing = conn.execute(
            text(
                "SELECT id, ts, local_date, meal, food_id, description, grams, kcal, "
                "protein_g, carbs_g, fat_g, fiber_g, micros, source FROM nutrition_entries "
                "WHERE id = :id AND deleted_at IS NULL"
            ),
            {"id": entry_id},
        ).first()
        if existing is None:
            raise ToolError(f"nutrition entry {entry_id} not found")
        _refuse_synced(existing.source, "meal", entry_id)

        # Rescale if grams changed
        target_kcal = kcal
        target_protein = protein_g
        target_carbs = carbs_g
        target_fat = fat_g
        target_fiber = fiber_g
        target_micros = existing.micros

        if grams is not None and existing.food_id is not None:
            food = conn.execute(
                text(
                    "SELECT kcal_100g, protein_100g, carbs_100g, fat_100g, fiber_100g, micros_100g "
                    "FROM foods WHERE id = :id"
                ),
                {"id": existing.food_id},
            ).first()
            if food is not None:
                ratio = grams / 100.0
                if target_kcal is None:
                    target_kcal = round(float(food.kcal_100g) * ratio, 1)
                if target_protein is None:
                    target_protein = round(float(food.protein_100g) * ratio, 1)
                if target_carbs is None:
                    target_carbs = round(float(food.carbs_100g) * ratio, 1)
                if target_fat is None:
                    target_fat = round(float(food.fat_100g) * ratio, 1)
                if target_fiber is None and food.fiber_100g is not None:
                    target_fiber = round(float(food.fiber_100g) * ratio, 1)
                if food.micros_100g and isinstance(food.micros_100g, dict):
                    target_micros = {
                        k: round(float(v) * ratio, 8)
                        for k, v in food.micros_100g.items()
                        if v is not None and float(v) > 0
                    }
                else:
                    target_micros = None
        elif grams is not None and existing.grams:
            ratio = grams / float(existing.grams)
            if target_kcal is None:
                target_kcal = round(float(existing.kcal) * ratio, 1)
            if target_protein is None:
                target_protein = round(float(existing.protein_g) * ratio, 1)
            if target_carbs is None:
                target_carbs = round(float(existing.carbs_g) * ratio, 1)
            if target_fat is None:
                target_fat = round(float(existing.fat_g) * ratio, 1)
            if target_fiber is None and existing.fiber_g is not None:
                target_fiber = round(float(existing.fiber_g) * ratio, 1)

        if ts is not None:
            utc_ts, local_date = _resolve_ts_and_date(ts)
            note = check_day(local_date)
        else:
            utc_ts = existing.ts
            local_date = existing.local_date
            note = {}

        meal_val = (
            meal.value
            if meal is not None and hasattr(meal, "value")
            else (str(meal) if meal is not None else None)
        )

        updated = conn.execute(
            text(
                "UPDATE nutrition_entries SET "
                "grams = COALESCE(:grams, grams), "
                "kcal = COALESCE(:kcal, kcal), "
                "protein_g = COALESCE(:prot, protein_g), "
                "carbs_g = COALESCE(:carbs, carbs_g), "
                "fat_g = COALESCE(:fat, fat_g), "
                "fiber_g = COALESCE(:fiber, fiber_g), "
                "meal = COALESCE(:meal, meal), "
                "description = COALESCE(:desc, description), "
                "micros = CAST(:micros AS jsonb), "
                "ts = :ts, "
                "local_date = :ld, "
                "updated_at = now() "
                "WHERE id = :id AND deleted_at IS NULL "
                "RETURNING id, ts, local_date, meal, food_id, description, grams, kcal, "
                "protein_g, carbs_g, fat_g, fiber_g, confidence, source, micros"
            ),
            {
                "id": entry_id,
                "grams": grams,
                "kcal": target_kcal,
                "prot": target_protein,
                "carbs": target_carbs,
                "fat": target_fat,
                "fiber": target_fiber,
                "meal": meal_val,
                "desc": description.strip() if description is not None else None,
                "micros": json.dumps(target_micros) if target_micros else None,
                "ts": utc_ts,
                "ld": local_date,
            },
        ).one()

    return {k: jsonable(v) for k, v in updated._mapping.items()} | note


def log_body_metric(
    weight_kg: Annotated[float | None, Field(ge=30, le=250)] = None,
    body_fat_pct: Annotated[float | None, Field(ge=1, le=70)] = None,
    waist_cm: Annotated[float | None, Field(ge=40, le=200)] = None,
    ts: Annotated[dt.datetime | None, Field(description="Default now")] = None,
    confirm: Annotated[
        bool, Field(description="Store a weight far from the recent average; ask the user first")
    ] = False,
) -> dict[str, Any]:
    """Log weight, body fat or waist.

    The first weight of a day counts (`day_weight_kg`), so logging again does not correct a
    mistake: delete the wrong entry with delete_entry.
    """
    if weight_kg is None and body_fat_pct is None and waist_cm is None:
        raise ToolError("at least one of weight_kg, body_fat_pct, or waist_cm must be provided")
    if weight_kg is not None and not (30 <= weight_kg <= 250):
        raise ToolError("weight_kg must be between 30 and 250 kg")
    if body_fat_pct is not None and not (1 <= body_fat_pct <= 70):
        raise ToolError("body_fat_pct must be between 1 and 70%")
    if waist_cm is not None and not (40 <= waist_cm <= 200):
        raise ToolError("waist_cm must be between 40 and 200 cm")

    utc_ts, local_date = _resolve_ts_and_date(ts)
    note = check_day(local_date)

    with get_engine(Role.rw).begin() as conn:
        if weight_kg is not None and not confirm:
            recent = conn.execute(
                text(
                    "SELECT avg_7d_kg FROM v_weight_trend "
                    "WHERE local_date BETWEEN CAST(:ld AS date) - 30 AND CAST(:ld AS date) - 1 "
                    "ORDER BY local_date DESC LIMIT 1"
                ),
                {"ld": local_date},
            ).scalar()
            if recent is not None and abs(weight_kg / float(recent) - 1) > MAX_WEIGHT_CHANGE:
                raise ToolError(
                    f"{weight_kg} kg is more than {MAX_WEIGHT_CHANGE:.0%} from the recent average "
                    f"of {rnd(recent, 0.1)} kg. Not saved: ask the user, then use confirm=true "
                    "if it is right"
                )
        row = conn.execute(
            text(
                "INSERT INTO body_metrics (ts, local_date, weight_kg, body_fat_pct, "
                "waist_cm, source) "
                "VALUES (:ts, :ld, :weight, :bf, :waist, 'chat') RETURNING id"
            ),
            {
                "ts": utc_ts,
                "ld": local_date,
                "weight": weight_kg,
                "bf": body_fat_pct,
                "waist": waist_cm,
            },
        ).one()

        weights = _day_weights(conn, local_date)

    return {
        "id": row.id,
        "local_date": jsonable(local_date),
        "weight_kg": weight_kg,
        **weights,
        **note,
    }


def _day_weights(conn: Connection, day: dt.date) -> dict[str, Any]:
    """The weight that counts for the day and the 7-day average up to it."""
    row = conn.execute(
        text(
            "SELECT (SELECT weight_kg FROM v_body_daily WHERE local_date = :ld) AS day, "
            "(SELECT avg_7d_kg FROM v_weight_trend WHERE local_date <= :ld "
            " ORDER BY local_date DESC LIMIT 1) AS average"
        ),
        {"ld": day},
    ).one()
    return {"day_weight_kg": rnd(row.day, 0.01), "avg_7d_kg": rnd(row.average, 0.1)}


class EntryKind(enum.StrEnum):
    meal = "meal"
    body_metric = "body_metric"
    exercise = "exercise"
    journal = "journal"
    coach_log = "coach_log"


# Table and columns of each kind. The coach log has no deleted_at: its rows go for good.
_ENTRIES = {
    EntryKind.meal: ("nutrition_entries", "ts, meal, description, grams, kcal, source"),
    EntryKind.body_metric: ("body_metrics", "ts, weight_kg, body_fat_pct, waist_cm, source"),
    EntryKind.exercise: ("exercise_sessions", "start_ts, activity_type, duration_min, source"),
    EntryKind.journal: ("journal_entries", "local_date, behavior, amount, note, source"),
    EntryKind.coach_log: ("coach_log", "ts, kind, title, body, source"),
}


def delete_entry(
    kind: EntryKind,
    entry_id: Annotated[
        int | None, Field(description="Without it nothing is deleted: the day's entries are listed")
    ] = None,
    date: Annotated[
        dt.date | None, Field(description="Day to list, default today (habits: yesterday)")
    ] = None,
) -> dict[str, Any]:
    """Delete one entry: a meal item, weight or waist, a hand-logged workout, a journal habit or
    a coach log entry.

    Synced entries are refused, the next sync would bring them back. A coach log entry is gone
    for good; the answer holds the last copy.
    """
    table, columns = _ENTRIES[kind]
    forever = kind is EntryKind.coach_log
    alive = "true" if forever else "deleted_at IS NULL"
    # Table and columns come from the constant above, never from input.
    select = f"SELECT id, {columns} FROM {table} WHERE {alive}"  # noqa: S608
    with get_engine(Role.rw).begin() as conn:
        if entry_id is None:
            # log_journal writes to yesterday, so that is where its mistakes are.
            day = date or today() - dt.timedelta(days=kind is EntryKind.journal)
            on_day = (
                "(ts AT TIME ZONE current_setting('TimeZone'))::date" if forever else "local_date"
            )
            rows = conn.execute(text(f"{select} AND {on_day} = :day ORDER BY id"), {"day": day})
            return {"deleted": False, "local_date": jsonable(day), **tabular(rows.all())}

        entry = conn.execute(text(f"{select} AND id = :id FOR UPDATE"), {"id": entry_id}).first()
        if entry is None:
            raise ToolError(f"{kind} entry {entry_id} not found")
        _refuse_synced(entry.source, kind, entry_id)
        change = (
            f"DELETE FROM {table} WHERE id = :id"  # noqa: S608
            if forever
            else f"UPDATE {table} SET deleted_at = now(), updated_at = now() "  # noqa: S608
            "WHERE id = :id RETURNING local_date"
        )
        result = conn.execute(text(change), {"id": entry_id})
        answer = {"deleted": True, **{k: jsonable(v) for k, v in entry._mapping.items()}}
        if kind is EntryKind.body_metric:
            answer |= _day_weights(conn, result.scalar_one())
    return answer


def log_checkin(
    date: Annotated[
        dt.date | None,
        Field(description="Default today"),
    ] = None,
    energy: Annotated[int | None, Field(ge=1, le=5)] = None,
    soreness: Annotated[int | None, Field(ge=1, le=5)] = None,
    stress: Annotated[int | None, Field(ge=1, le=5)] = None,
    motivation: Annotated[int | None, Field(ge=1, le=5)] = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Log or update how the user feels today, each 1-5."""
    if all(v is None for v in (energy, soreness, stress, motivation, notes)):
        raise ToolError("at least one check-in field must be provided")

    for name, val in [
        ("energy", energy),
        ("soreness", soreness),
        ("stress", stress),
        ("motivation", motivation),
    ]:
        if val is not None and not (1 <= val <= 5):
            raise ToolError(f"{name} must be between 1 and 5")

    d = date or today()
    note = check_day(d)

    with get_engine(Role.rw).begin() as conn:
        row = conn.execute(
            text(
                "INSERT INTO checkins (local_date, energy, soreness, stress, motivation, "
                "notes, source) "
                "VALUES (:ld, :energy, :soreness, :stress, :motivation, :notes, 'chat') "
                "ON CONFLICT (local_date) DO UPDATE SET "
                "energy = COALESCE(EXCLUDED.energy, checkins.energy), "
                "soreness = COALESCE(EXCLUDED.soreness, checkins.soreness), "
                "stress = COALESCE(EXCLUDED.stress, checkins.stress), "
                "motivation = COALESCE(EXCLUDED.motivation, checkins.motivation), "
                "notes = COALESCE(EXCLUDED.notes, checkins.notes), "
                "updated_at = now() "
                "RETURNING local_date, energy, soreness, stress, motivation, notes"
            ),
            {
                "ld": d,
                "energy": energy,
                "soreness": soreness,
                "stress": stress,
                "motivation": motivation,
                "notes": notes,
            },
        ).one()

    return {k: jsonable(v) for k, v in row._mapping.items()} | note


def log_exercise_session(
    activity_type: Annotated[str, Field(description="e.g. bjj, climbing, cycling")],
    start_ts: dt.datetime,
    duration_min: Annotated[int, Field(ge=1, le=1440)],
    notes: str | None = None,
    rpe: Annotated[int | None, Field(ge=1, le=10)] = None,
    avg_hr: Annotated[int | None, Field(ge=30, le=250)] = None,
) -> dict[str, Any]:
    """Log a workout by hand, for when the watch was not worn."""
    if not activity_type.strip():
        raise ToolError("activity_type cannot be empty")
    if duration_min <= 0:
        raise ToolError("duration_min must be positive")
    if rpe is not None and not (1 <= rpe <= 10):
        raise ToolError("rpe must be between 1 and 10")
    if avg_hr is not None and not (30 <= avg_hr <= 250):
        raise ToolError("avg_hr must be between 30 and 250 bpm")

    tz = get_settings().tz
    if start_ts.tzinfo is None:
        utc_start = start_ts.replace(tzinfo=tz).astimezone(dt.UTC)
    else:
        utc_start = start_ts.astimezone(dt.UTC)

    end_ts = utc_start + dt.timedelta(minutes=duration_min)
    local_date = utc_start.astimezone(tz).date()
    note = check_day(local_date)

    with get_engine(Role.rw).begin() as conn:
        row = conn.execute(
            text(
                "INSERT INTO exercise_sessions (activity_type, start_ts, end_ts, local_date, "
                "duration_min, notes, rpe, avg_hr, source) "
                "VALUES (:act, :start, :end, :ld, :dur, :notes, :rpe, :hr, 'manual') RETURNING id"
            ),
            {
                "act": activity_type.strip(),
                "start": utc_start,
                "end": end_ts,
                "ld": local_date,
                "dur": duration_min,
                "notes": notes.strip() if notes else None,
                "rpe": rpe,
                "hr": avg_hr,
            },
        ).one()

    return {"id": row.id, **note}


def register(server: MCPServer) -> None:
    add_tool(server, search_food, READ_EXTERNAL)
    add_tool(server, save_food, WRITE)
    add_tool(server, log_meal, WRITE)
    add_tool(server, update_nutrition_entry, UPSERT)
    add_tool(server, log_body_metric, WRITE)
    add_tool(server, log_checkin, UPSERT)
    add_tool(server, log_exercise_session, WRITE)
    add_tool(server, delete_entry, DESTRUCTIVE)
