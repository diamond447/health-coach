"""`db sync-roles` on a server that has none of the roles, as before a restore."""

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from health_coach.db import admin
from health_coach.db.engine import Role


def _roles(owner: Engine) -> dict[str, Any]:
    with owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT rolname, rolconnlimit, rolconfig FROM pg_roles WHERE rolname = ANY(:names)"
            ),
            {"names": list(admin.ROLE_SETTINGS)},
        )
        return {r.rolname: (r.rolconnlimit, sorted(r.rolconfig or [])) for r in rows}


@pytest.fixture
def spare_role(owner: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A role name that does not exist yet; the real ones own grants of other tests."""
    name = "hc_spare_role"
    monkeypatch.setattr(admin, "role_passwords", lambda _settings: {name: "secret"})
    monkeypatch.setitem(admin.ROLE_SETTINGS, name, admin.ROLE_SETTINGS["coach_ro"])
    yield name
    with owner.begin() as conn:
        conn.execute(text(f"DROP ROLE IF EXISTS {name}"))


def test_sync_roles_covers_every_role() -> None:
    assert {role.value for role in Role} - {"owner"} <= set(admin.ROLE_SETTINGS)


def test_sync_roles_sets_what_the_migrations_set(owner: Engine) -> None:
    before = _roles(owner)
    with owner.begin() as conn:
        for role in admin.ROLE_SETTINGS:
            conn.execute(text(f"ALTER ROLE {role} RESET ALL"))
    assert all(not config for _limit, config in _roles(owner).values())
    admin.sync_roles()
    assert _roles(owner) == before


def test_sync_roles_creates_a_missing_role(owner: Engine, spare_role: str) -> None:
    assert admin.sync_roles() == [spare_role]
    assert "statement_timeout=5s" in _roles(owner)[spare_role][1]
