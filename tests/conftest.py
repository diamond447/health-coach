"""Shared fixtures. Database tests need HC_TEST_DATABASE_URL (a superuser on a scratch
server); each test session creates and drops its own database."""

import os
import secrets
from collections.abc import Callable, Iterator

import httpx
import pytest
from sqlalchemy import Engine, create_engine, make_url, text

from health_coach.config import Settings, get_settings
from health_coach.db.engine import Role, get_engine

# Tests must not pick up a developer's .env.
Settings.model_config["env_file"] = None

# Fixed on purpose: roles are cluster-wide, so parallel test runs on one server must agree.
ROLE_PASSWORD = "test-role-password"


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    base = os.environ.get("HC_TEST_DATABASE_URL")
    if not base:
        pytest.skip("HC_TEST_DATABASE_URL not set")
    name = "hc_test_" + secrets.token_hex(4)
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(base).set(database=name)
    try:
        yield url.render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _role_url(owner_url: str, role: str) -> str:
    url = make_url(owner_url).set(username=role, password=ROLE_PASSWORD)
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_db(database_url: str) -> Iterator[str]:
    """A database at head with service roles able to log in."""
    mp = pytest.MonkeyPatch()
    mp.setenv("HC_DATABASE_URL", database_url)
    mp.setenv("HC_RO_DATABASE_URL", _role_url(database_url, "coach_ro"))
    mp.setenv("HC_RW_DATABASE_URL", _role_url(database_url, "coach_rw"))
    mp.setenv("HC_INGEST_DATABASE_URL", _role_url(database_url, "ingest"))
    mp.setenv("HC_WEB_JOURNAL_DATABASE_URL", _role_url(database_url, "web_journal"))
    # The fixtures build data around Prague calendar days.
    mp.setenv("HC_TIMEZONE", "Europe/Prague")
    get_settings.cache_clear()
    get_engine.cache_clear()

    from health_coach.db.admin import sync_roles, upgrade

    upgrade()
    sync_roles()
    try:
        yield database_url
    finally:
        for role in Role:
            get_engine(role).dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()
        mp.undo()


# Emptying ~30 tables with TRUNCATE costs ~100 ms per test (it swaps every relation
# file); DELETE without FK triggers plus a sequence reset takes a few ms on test-sized
# data. One round trip.
_RESET_SQL = """
DO $$
DECLARE r record;
BEGIN
    SET LOCAL session_replication_role = replica;
    FOR r IN SELECT tablename FROM pg_tables
             WHERE schemaname = 'public' AND tablename <> 'alembic_version' LOOP
        EXECUTE format('DELETE FROM %I', r.tablename);
    END LOOP;
    FOR r IN SELECT schemaname, sequencename FROM pg_sequences
             WHERE schemaname = 'public' AND last_value IS NOT NULL LOOP
        PERFORM setval(format('%I.%I', r.schemaname, r.sequencename), 1, false);
    END LOOP;
END
$$
"""


@pytest.fixture
def owner(migrated_db: str) -> Iterator[Engine]:
    """Owner engine; every table is emptied and identities restart after the test."""
    engine = get_engine(Role.owner)
    yield engine
    with engine.begin() as conn:
        conn.execute(text(_RESET_SQL))


Site = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def internet(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> dict[str, Site]:
    """The internet a test sees: empty until the test adds a host. A request to any other
    host fails the test, so none depends on GitHub or Open Food Facts being up.
    Tests marked `live` see the real one."""
    sites: dict[str, Site] = {}
    if request.node.get_closest_marker("live"):
        return sites
    real = httpx.HTTPTransport.handle_request
    real_async = httpx.AsyncHTTPTransport.handle_async_request

    def local(request: httpx.Request) -> bool:
        host = request.url.host
        if host not in sites and host not in {"localhost", "127.0.0.1"}:
            pytest.fail(f"unexpected request to {request.url}")
        return host not in sites

    def handle(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        return real(self, request) if local(request) else sites[request.url.host](request)

    async def handle_async(
        self: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if local(request):
            return await real_async(self, request)
        return sites[request.url.host](request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    return sites
