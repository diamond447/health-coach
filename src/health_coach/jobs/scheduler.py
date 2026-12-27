"""Worker process: runs ingest and analytics jobs on a schedule."""

import datetime as dt
import logging
import signal
import threading

from apscheduler.events import EVENT_SCHEDULER_STARTED
from apscheduler.schedulers.blocking import BlockingScheduler

from health_coach.config import Settings, get_settings
from health_coach.db.engine import Role, get_engine
from health_coach.ingest import state
from health_coach.jobs import runner
from health_coach.jobs.runner import run_job

log = logging.getLogger(__name__)


# Scores are recomputed right after an ingest that brought data, instead of waiting for
# the next scores_recent run (which stays as a safety net). At most a week back: about
# 25 ms a day.
SCORES_AFTER_INGEST_MAX_DAYS = 7


def _scores_after_ingest(days_back: int) -> None:
    from health_coach.jobs.scores import refresh_scores

    refresh_scores(get_engine(Role.ingest), days_back=min(days_back, SCORES_AFTER_INGEST_MAX_DAYS))


def opengym_workouts() -> None:
    from health_coach.ingest.opengym import sync_opengym_workouts

    engine = get_engine(Role.ingest)
    changed: list[bool] = []
    run_job("opengym", "workouts", lambda: changed.append(sync_opengym_workouts(engine)))
    if any(changed):
        # Muscular load comes from the strength sets; history edits are rare, a week is plenty.
        _scores_after_ingest(SCORES_AFTER_INGEST_MAX_DAYS)


def opengym_catalogue() -> None:
    from health_coach.ingest.opengym import sync_opengym_catalogue

    engine = get_engine(Role.ingest)
    run_job("opengym", "catalogue", lambda: sync_opengym_catalogue(engine))


def google_health(days_back: int, only: tuple[str, ...] = ()) -> None:
    from health_coach.ingest.google_health.client import GoogleHealthClient
    from health_coach.ingest.google_health.datatypes import DATA_TYPES
    from health_coach.ingest.google_health.oauth import ReauthRequired
    from health_coach.ingest.google_health.sync import SOURCE, catch_up, sync_type, window

    engine = get_engine(Role.ingest)
    start, end = window(days_back)
    rows: list[int] = []
    with GoogleHealthClient(engine, get_settings()) as client:
        for spec in DATA_TYPES:
            if only and spec.name not in only:
                continue
            run_job(
                SOURCE,
                spec.name,
                lambda spec=spec: rows.append(  # type: ignore[misc]
                    sync_type(client, engine, spec, catch_up(engine, spec, start), end).rows
                ),
                alert_now=(ReauthRequired,),
            )
    if any(rows):
        _scores_after_ingest(days_back)


def derived_snapshot() -> None:
    from health_coach.jobs.derived import snapshot_tdee
    from health_coach.mcp_server.common import today

    engine = get_engine(Role.ingest)
    run_job("worker", "derived", lambda: snapshot_tdee(engine, today()))


def scores_recent() -> None:
    from health_coach.jobs.scores import refresh_scores

    engine = get_engine(Role.ingest)
    refresh_scores(engine, days_back=1)


# Edits reach further back than the runs above (a workout corrected in openGym, a month of
# sleep on Sundays), and a new max heart rate or algorithm changes every day. A year is what
# the 26 weekly healthspan estimates average.
SCORES_HISTORY_DAYS = 365


def scores_history() -> None:
    from health_coach.jobs.scores import refresh_scores

    engine = get_engine(Role.ingest)
    refresh_scores(engine, days_back=SCORES_HISTORY_DAYS)


def healthspan_recent() -> None:
    from health_coach.jobs.healthspan import healthspan_recent as _healthspan_recent

    _healthspan_recent()


def data_quality() -> None:
    from health_coach.jobs.quality import check_and_notify

    run_job("worker", "data_quality", lambda: check_and_notify(get_engine(Role.ingest)))


def morning_recovery() -> None:
    from health_coach.jobs.pushes import run_morning_recovery

    run_job("worker", "morning_recovery", lambda: run_morning_recovery(get_engine(Role.ingest)))


def bedtime_reminder() -> None:
    from health_coach.jobs.pushes import run_bedtime_reminder

    run_job("worker", "bedtime_reminder", lambda: run_bedtime_reminder(get_engine(Role.ingest)))


def _alert(title: str, body: str) -> None:
    from health_coach.notify.ntfy import NtfyClient

    NtfyClient().send(title, body, priority=4, tags=["rotating_light"])


def _never_synced(source: str, data_type: str) -> bool:
    with get_engine(Role.ingest).connect() as conn:
        return state.last_success(conn, source, data_type) is None


def build_scheduler(settings: Settings) -> BlockingScheduler:
    scheduler = BlockingScheduler(
        timezone=settings.tz,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600},
    )
    now = dt.datetime.now(settings.tz)
    scheduler.add_job(derived_snapshot, "cron", hour=4, minute=30, id="derived_snapshot")
    scheduler.add_job(
        scores_recent,
        "interval",
        minutes=30,
        id="scores_recent",
        next_run_time=now + dt.timedelta(minutes=10),
    )
    scheduler.add_job(scores_history, "cron", hour=4, minute=45, id="scores_history")
    scheduler.add_job(healthspan_recent, "cron", hour=5, minute=0, id="healthspan_recent")
    if settings.opengym_url and settings.token_key:
        scheduler.add_job(
            opengym_workouts,
            "interval",
            minutes=15,
            id="opengym_workouts",
            next_run_time=now,
        )
        scheduler.add_job(opengym_catalogue, "cron", hour=3, minute=30, id="opengym_catalogue")
    else:
        log.warning("openGym not configured: openGym jobs disabled")
    if settings.ntfy_topic:
        scheduler.add_job(data_quality, "cron", hour=9, minute=0, id="data_quality")
        scheduler.add_job(
            morning_recovery,
            "cron",
            hour="5-11",
            minute="*/10",
            id="morning_recovery",
        )
        scheduler.add_job(
            bedtime_reminder,
            "interval",
            minutes=5,
            id="bedtime_reminder",
            next_run_time=now,
        )
    else:
        log.warning("ntfy not configured: alerts and data-quality notifications disabled")
    if settings.google_client_id and settings.google_client_secret and settings.token_key:
        from health_coach.ingest.google_health.datatypes import SLOW_SETTLING

        # Today and yesterday every 30 minutes; watches sync late and revise data, so
        # re-read a week every night and the slow-settling types for a month weekly.
        scheduler.add_job(
            google_health,
            "interval",
            minutes=30,
            args=[1],
            id="google_recent",
            next_run_time=dt.datetime.now(settings.tz),
        )
        scheduler.add_job(google_health, "cron", hour=4, minute=0, args=[7], id="google_week")
        scheduler.add_job(
            google_health,
            "cron",
            day_of_week="sun",
            hour=5,
            minute=0,
            args=[30, SLOW_SETTLING],
            id="google_month",
        )
    else:
        log.warning("Google Health not configured: Google jobs disabled")
    return scheduler


def _stop_on_sigterm(scheduler: BlockingScheduler) -> None:
    # The worker is PID 1 of its container, where a signal without a handler does nothing:
    # Docker would wait 10 seconds and kill it, possibly in the middle of a job.
    # Not sys.exit() in the handler: APScheduler catches it when it is just submitting a job.
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())

    def wait_and_stop() -> None:
        stop.wait()
        scheduler.shutdown(wait=False)  # Python still waits for the job that is running

    scheduler.add_listener(
        lambda _event: threading.Thread(target=wait_and_stop, daemon=True).start(),
        EVENT_SCHEDULER_STARTED,
    )


def run(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    if settings.ntfy_topic:
        runner.alert = _alert
    scheduler = build_scheduler(settings)
    _stop_on_sigterm(scheduler)
    if settings.opengym_url and settings.token_key and _never_synced("opengym", "catalogue"):
        opengym_catalogue()
    log.info("worker started with %d jobs", len(scheduler.get_jobs()))
    scheduler.start()
