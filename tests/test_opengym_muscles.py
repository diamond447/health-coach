from typing import Any

import pytest

from health_coach.opengym.catalogue import search_catalogue
from health_coach.opengym.muscles import MUSCLES, canonical_muscle, exercise_muscles
from health_coach.web.queries._common import MUSCLE_LABELS

# As in openGym's exercises-data.js, where mg repeats the first supporting muscle.
BENCH = {
    "n": "barbell bench press",
    "tg": "pectorals",
    "mg": "triceps",
    "sm": ["triceps", "shoulders"],
}
PULLDOWN = {"n": "cable pulldown", "tg": "lats", "mg": "biceps", "sm": ["biceps", "forearms"]}
RAISE = {"n": "dumbbell lateral raise", "tg": "delts", "mg": "traps", "sm": ["traps", "trapezius"]}


@pytest.mark.parametrize(
    ("exercise", "primary", "secondary"),
    [
        (BENCH, ["chest"], ["triceps", "shoulders"]),
        (PULLDOWN, ["lats"], ["biceps", "forearms"]),
        (RAISE, ["shoulders"], ["traps"]),
        # Custom exercises: slugs of the muscle map, several primaries, or a body part only
        ({"tg": "gluteal", "primaries": ["gluteal", "hamstring"]}, ["glutes", "hamstrings"], []),
        ({"tg": "", "bp": "chest"}, ["chest"], []),
        ({"tg": "", "bp": "upper legs"}, [], []),
        ({"tg": "cardiovascular system", "bp": "cardio", "sm": ["calves"]}, [], ["calves"]),
    ],
)
def test_exercise_muscles(
    exercise: dict[str, Any], primary: list[str], secondary: list[str]
) -> None:
    assert exercise_muscles(exercise) == (primary, secondary)


def test_canonical_names() -> None:
    assert {canonical_muscle(n) for n in ("quads", "Quadriceps", "quads ")} == {"quads"}
    assert canonical_muscle("hip-flexors") == canonical_muscle("hip flexors") == "hip_flexors"
    # openGym 1.4.5 names the head of the shoulder
    assert canonical_muscle("front delts") == "front_delts"
    assert canonical_muscle("rotator cuff") == "rear_delts"
    assert canonical_muscle("unheard of") == "unheard_of"
    assert set(MUSCLE_LABELS) == set(MUSCLES)
    assert len(set(MUSCLE_LABELS.values())) == len(MUSCLES)


def test_search_puts_the_exercises_that_train_the_muscle_first() -> None:
    pushdown = {"n": "cable pushdown", "tg": "triceps", "mg": "forearms", "sm": ["forearms"]}
    assert search_catalogue([BENCH, pushdown], muscle="triceps") == [pushdown, BENCH]
