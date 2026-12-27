"""Muscles of an openGym exercise under one name each.

The catalogue names the trained muscle in `tg` and the supporting ones in `sm`. Its `mg`
is not the muscle group but a copy of the first `sm`: for a bench press `triceps`.
Spellings differ between the two fields (`delts`, `shoulders`, `rear deltoids`) and custom
exercises use a third set (`gluteal`, `upper-back`), so sums per muscle need one name.
Grouping follows openGym's lib/muscles.js. Since 1.4.5 it has the three heads of the shoulder;
plain `shoulders` is what an older plan or a custom exercise says.
"""

from collections.abc import Iterable
from typing import Any

_SPELLINGS: dict[str, tuple[str, ...]] = {
    "chest": ("pectorals", "upper chest"),
    "lats": ("latissimus dorsi",),
    "upper_back": ("back", "rhomboids"),
    "lower_back": ("spine",),
    "traps": ("trapezius", "levator scapulae", "neck"),
    "shoulders": ("delts", "deltoids"),
    "front_delts": (),
    "side_delts": (),
    "rear_delts": ("rear deltoids", "rotator cuff"),
    "biceps": ("brachialis",),
    "triceps": (),
    "forearms": (
        "forearm",
        "wrists",
        "wrist flexors",
        "wrist extensors",
        "grip muscles",
        "lower arms",
    ),
    "abs": ("core", "abdominals", "lower abs", "waist"),
    "obliques": (),
    "serratus": ("serratus anterior",),
    "glutes": ("gluteal", "abductors"),
    "quads": ("quadriceps",),
    "hamstrings": ("hamstring",),
    "adductors": ("groin", "inner thighs"),
    "hip_flexors": (),
    "calves": ("soleus", "lower legs"),
    "shins": ("tibialis",),
}
MUSCLES = tuple(_SPELLINGS)

# Too small to track, or no muscle at all.
_IGNORED = frozenset(
    {"ankles", "ankle stabilizers", "feet", "hands", "sternocleidomastoid", "cardiovascular system"}
)


def _key(name: str) -> str:
    return " ".join(name.lower().replace("-", " ").replace("_", " ").split())


_CANONICAL = {
    _key(spelling): muscle
    for muscle, spellings in _SPELLINGS.items()
    for spelling in (muscle, *spellings)
}


def canonical_muscle(name: str) -> str | None:
    """One name per muscle; None for what is not tracked. Unknown names are kept."""
    key = _key(name)
    if not key or key in _IGNORED:
        return None
    return _CANONICAL.get(key, key.replace(" ", "_"))


def _canonical(names: Iterable[Any]) -> list[str]:
    found = (canonical_muscle(str(name)) for name in names if name)
    return list(dict.fromkeys(m for m in found if m))


def exercise_muscles(ex: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Primary and secondary muscles of a catalogue or custom exercise."""
    primary = _canonical(ex.get("primaries") or [ex.get("tg")])
    if not primary and not ex.get("tg"):
        # An imported custom exercise has only a body part; the ones that cover several
        # muscles ("upper legs") say nothing about which of them was trained.
        primary = [m for m in _canonical([ex.get("bp")]) if m in MUSCLES]
    secondary = _canonical(ex.get("sm") or ex.get("secondaries") or [])
    return primary, [m for m in secondary if m not in primary]
