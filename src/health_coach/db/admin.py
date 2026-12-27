"""Database administration: migrations and role logins."""

from importlib.resources import files

from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import make_url

from health_coach.config import Settings, get_settings
from health_coach.db.engine import Role, get_engine

# The settings of the migrations. Roles belong to the whole server and are not in a dump,
# so a database restored on a new server gets them from here.
ROLE_SETTINGS: dict[str, dict[str, str]] = {
    "coach_ro": {
        "default_transaction_read_only": "on",
        "statement_timeout": "5s",
        "idle_in_transaction_session_timeout": "30s",
        "lock_timeout": "2s",
        "max_parallel_workers_per_gather": "0",
        "work_mem": "32MB",
        "temp_file_limit": "256MB",
    },
    "coach_rw": {
        "statement_timeout": "10s",
        "idle_in_transaction_session_timeout": "30s",
    },
    "ingest": {},
    "web_journal": {
        "statement_timeout": "5s",
        "idle_in_transaction_session_timeout": "30s",
    },
    "grafana_ro": {
        "default_transaction_read_only": "on",
        "statement_timeout": "15s",
        "idle_in_transaction_session_timeout": "60s",
        "max_parallel_workers_per_gather": "0",
        "work_mem": "32MB",
        "temp_file_limit": "512MB",
    },
}
CONNECTION_LIMITS = {"coach_ro": 20, "grafana_ro": 10}


def alembic_config(settings: Settings | None = None) -> Config:
    settings = settings or get_settings()
    cfg = Config()
    cfg.set_main_option("script_location", str(files("health_coach.db") / "migrations"))
    url = settings.database_url.get_secret_value()
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(revision: str = "head", settings: Settings | None = None) -> None:
    command.upgrade(alembic_config(settings), revision)


def role_passwords(settings: Settings) -> dict[str, str | None]:
    """Login passwords per role, taken from the service URLs (None keeps NOLOGIN)."""
    passwords: dict[str, str | None] = {}
    for role, url in (
        (Role.ro, settings.ro_database_url),
        (Role.rw, settings.rw_database_url),
        (Role.ingest, settings.ingest_database_url),
        (Role.web_journal, settings.web_journal_database_url),
    ):
        if url is None or not url.get_secret_value():
            passwords[role.value] = None
            continue
        parsed = make_url(url.get_secret_value())
        if parsed.username != role.value:
            raise ValueError(f"{role.value} URL must log in as {role.value}, not {parsed.username}")
        passwords[role.value] = parsed.password
    grafana = settings.grafana_db_password
    passwords["grafana_ro"] = (
        grafana.get_secret_value() if (grafana and grafana.get_secret_value()) else None
    )
    return passwords


def sync_roles(settings: Settings | None = None) -> list[str]:
    """Create missing service roles, give each LOGIN with its configured password and its
    limits, and set the database time zone to HC_TIMEZONE. Returns updated roles.

    Needs no tables, so it also prepares a new server for a restore."""
    settings = settings or get_settings()
    updated = []
    engine = get_engine(Role.owner)
    with engine.begin() as conn:
        raw = conn.connection.driver_connection
        assert raw is not None
        for role, password in role_passwords(settings).items():
            if not raw.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                raw.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
            if password:
                stmt = sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            else:
                stmt = sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role))
            raw.execute(stmt)
            for name, value in ROLE_SETTINGS[role].items():
                raw.execute(
                    sql.SQL("ALTER ROLE {} SET {} = {}").format(
                        sql.Identifier(role), sql.Identifier(name), sql.Literal(value)
                    )
                )
            raw.execute(
                sql.SQL("ALTER ROLE {} CONNECTION LIMIT {}").format(
                    sql.Identifier(role), sql.Literal(CONNECTION_LIMITS.get(role, -1))
                )
            )
            updated.append(role)
        # Default for sessions that do not set it (Grafana, psql); the app sets it itself.
        cur = raw.execute("SELECT current_database()").fetchone()
        assert cur is not None
        raw.execute(
            sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC").format(sql.Identifier(cur[0]))
        )
        raw.execute(
            sql.SQL("ALTER DATABASE {} SET timezone TO {}").format(
                sql.Identifier(cur[0]), sql.Literal(settings.tz.key)
            )
        )
    return updated
