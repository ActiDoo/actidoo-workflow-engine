# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import asyncio
import datetime
import hashlib
import inspect
import logging
import time
import traceback
import uuid
from dataclasses import dataclass
from typing import Callable

import asyncer
import croniter
import pytz
import sqlalchemy.types as ty
import venusian
from sqlalchemy import Connection, func, literal_column, select, text
from sqlalchemy.dialects.mysql import JSON, insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.schema import Table

from actidoo_wfe.constants import CRON_TIMEZONE, INSTANCE_NAME
from actidoo_wfe.database import Base, SessionLocal, UTCDateTime, create_null_pool_engine
from actidoo_wfe.helpers.time import (
    dt_ago_naive,
    dt_in_aware,
    dt_now_naive,
    to_timezone_naive_in_utc,
)
from actidoo_wfe.settings import Settings

_log = logging.getLogger(__name__)

_RETRY_COUNT_PARAM = "_cron_retry_count"

# When does a master-lock timeout?
_lease_duration = 30

# How often do we refresh the master-lock?
_refresh_lease = 5

# How often do we want to compute the schedule for cron tasks?
_schedule_every = 30

# When do we want to delete task results?
_keep_task_results = dict(days=10)

# If a worker has not tasks, how long should it wait for polling?
_worker_idle_sleep_seconds = 5

# Assertion that the master-lock refresh time is not too big
assert _refresh_lease < _lease_duration / 2


class MasterInstance(Base):
    __tablename__ = "master_instance"

    id: Mapped[int] = mapped_column(ty.Integer, primary_key=True)
    instance_name: Mapped[str] = mapped_column(ty.String(255), nullable=False, unique=True)
    last_updated: Mapped[datetime.datetime] = mapped_column(UTCDateTime(), server_default=func.now())


class TaskQueue(Base):
    __tablename__ = "ts_queue"

    id: Mapped[uuid.UUID] = mapped_column(ty.Uuid, primary_key=True, default=uuid.uuid4)
    execute_after: Mapped[datetime.datetime] = mapped_column(UTCDateTime(), nullable=True, default=None)
    name: Mapped[str] = mapped_column(ty.String(255), nullable=False)
    params: Mapped[dict] = mapped_column(JSON(), nullable=False, default={})
    key_concurrent: Mapped[str | None] = mapped_column(ty.String(255), nullable=True, index=True, default=None)
    key_dedup: Mapped[str | None] = mapped_column(ty.String(255), nullable=True, index=True, default=None)


class TaskResult(Base):
    __tablename__ = "ts_results"

    id: Mapped[uuid.UUID] = mapped_column(ty.Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(ty.String(255), nullable=False, index=True)
    executed_at: Mapped[datetime.datetime] = mapped_column(UTCDateTime(), nullable=False, index=True)
    params: Mapped[dict] = mapped_column(JSON(), nullable=False, default={})
    result: Mapped[dict] = mapped_column(JSON(), nullable=False, default={})
    error_log: Mapped[str] = mapped_column(ty.Text, nullable=False, default="")
    is_error: Mapped[bool] = mapped_column(ty.Boolean, nullable=False, default=False)
    key_concurrent: Mapped[str | None] = mapped_column(ty.String(255), nullable=True, index=True, default=None)
    key_dedup: Mapped[str | None] = mapped_column(ty.String(255), nullable=True, index=True, default=None)


t_master_instance: Table = MasterInstance.__table__  # type: ignore
t_task_queue: Table = TaskQueue.__table__  # type: ignore
t_task_results: Table = TaskResult.__table__  # type: ignore


class CancelledStatus:
    def __init__(self):
        self.is_cancelled = False


async def run_scheduler(settings: Settings):
    cancelled_status = CancelledStatus()
    try:
        _log.info("Starting scheduler")
        await asyncio.gather(
            asyncer.asyncify(loop_elect_master_instance, abandon_on_cancel=True)(settings=settings, instance_name=INSTANCE_NAME, cancelled_status=cancelled_status),
            asyncer.asyncify(loop_schedule_next_executions, abandon_on_cancel=True)(settings=settings, instance_name=INSTANCE_NAME, cancelled_status=cancelled_status),
            asyncer.asyncify(loop_worker, abandon_on_cancel=True)(settings=settings, cancelled_status=cancelled_status),
        )
    except asyncio.CancelledError:
        cancelled_status.is_cancelled = True
        _log.info("Stopping scheduler")


def loop_elect_master_instance(settings: Settings, instance_name: str, cancelled_status: CancelledStatus):
    while True:
        if cancelled_status.is_cancelled:
            break

        engine = None
        try:
            engine = create_null_pool_engine(settings=settings, isolation_level="READ COMMITTED")
            # we use read committed with "for update" selects to achieve consistency
            # (https://vladmihalcea.com/a-beginners-guide-to-database-locking-and-the-lost-update-phenomena/)
            with engine.connect() as conn:
                elect_master_instance(conn, instance_name=instance_name)
        except Exception:
            _log.exception("error during master election")
        finally:
            if engine is not None:
                engine.dispose()

        for i in range(0, _refresh_lease):
            if not cancelled_status.is_cancelled:
                time.sleep(1.0)


def elect_master_instance(conn: Connection, instance_name):
    try:
        conn.execute(text("LOCK TABLES master_instance WRITE;"))

        row = conn.execute(
            select(
                t_master_instance.c.id,
                t_master_instance.c.instance_name,
                t_master_instance.c.last_updated,
                literal_column(f"DATE_SUB(CURRENT_TIMESTAMP, INTERVAL {_lease_duration} SECOND)", UTCDateTime).label("mintime"),
            )
            .select_from(t_master_instance)
            .with_for_update(),
        ).fetchone()

        if row is None:
            conn.execute(
                insert(t_master_instance).values(
                    id=1,
                    instance_name=instance_name,
                    last_updated=text("CURRENT_TIMESTAMP"),
                ),
            )
        elif row.instance_name == instance_name or row.last_updated < row.mintime:
            conn.execute(
                t_master_instance.update().values(
                    id=1,
                    instance_name=instance_name,
                    last_updated=text("CURRENT_TIMESTAMP"),
                ),
            )
        else:
            conn.rollback()
            return None

        conn.commit()
        return instance_name
    except OperationalError:
        _log.exception("Error during master election")
        conn.rollback()
        return None
    except Exception:
        _log.exception("Error during master election")
        conn.rollback()
        return None
    finally:
        conn.execute(text("UNLOCK TABLES"))


def is_master_instance(conn: Connection, instance_name):
    try:
        row = conn.execute(
            select(
                t_master_instance.c.id,
                t_master_instance.c.instance_name,
                t_master_instance.c.last_updated,
                literal_column(f"DATE_SUB(CURRENT_TIMESTAMP, INTERVAL {_lease_duration} SECOND)", UTCDateTime).label("mintime"),
            ).select_from(t_master_instance),
        ).fetchone()
        if row is not None and row.instance_name == instance_name and row.last_updated >= row.mintime:
            return True
        return False
    except OperationalError:
        _log.exception("Error during master check")
        return False
    except Exception:
        _log.exception("Error during master check")
        return False
    finally:
        conn.rollback()


@dataclass(frozen=True)
class TaskRetryPolicy:
    """Additional attempts after a matching exception; no policy means no retry."""

    retry_delay_seconds: int
    max_retries: int
    retry_on: tuple[type[Exception], ...] = (Exception,)

    def __post_init__(self):
        if self.retry_delay_seconds <= 0:
            raise ValueError("retry_delay_seconds must be positive")
        if self.max_retries < 0:
            raise ValueError("max_retries must be non-negative")


# Existing extensions import this name for their cron schedules.
CronRetryPolicy = TaskRetryPolicy


class CronTask:
    def __init__(self, name: str, cron: str | None, func: Callable, retry_policy: "TaskRetryPolicy | None" = None):
        self.cron_expression = cron
        base = dt_now_naive().astimezone(pytz.timezone(CRON_TIMEZONE))
        self.croniter = croniter.croniter(cron, start_time=base, day_or=False) if cron else None
        self.func = func
        self.name = name
        self.minimum_interval = self._compute_minimum_interval(base)
        self.retry_policy = retry_policy

    def _compute_minimum_interval(self, base_time: datetime.datetime) -> datetime.timedelta | None:
        if self.croniter is None:
            return None
        try:
            preview_iter = croniter.croniter(self.cron_expression, start_time=base_time, day_or=False)
            first = preview_iter.get_next(datetime.datetime)
            second = preview_iter.get_next(datetime.datetime)
            delta = second - first
            if delta <= datetime.timedelta(0):
                return None
            return delta
        except Exception:
            _log.exception("Unable to derive minimum interval for cron task %s", self.name)
            return None

    def next(self):
        if self.croniter is None:
            return None
        return self.croniter.get_next(ret_type=datetime.datetime, start_time=dt_now_naive().astimezone(pytz.timezone(CRON_TIMEZONE)))


def _get_last_task_execution(db: Session, task_name: str) -> datetime.datetime | None:
    row = db.execute(
        select(t_task_results.c.executed_at).where(t_task_results.c.name == task_name).order_by(t_task_results.c.executed_at.desc()).limit(1),
    ).fetchone()
    if row is None:
        return None
    return row.executed_at


def _next_allowed_execution(db: Session, task: CronTask) -> datetime.datetime | None:
    if task.minimum_interval is None:
        return None

    last_execution = _get_last_task_execution(db=db, task_name=task.name)
    if last_execution is None:
        return None

    next_allowed = last_execution + task.minimum_interval
    now = datetime.datetime.now(datetime.timezone.utc)
    if next_allowed <= now:
        return None
    return next_allowed


def _get_retry_count_from_params(params: dict | None) -> int:
    if not params:
        return 0
    return int(params.get(_RETRY_COUNT_PARAM, 0))


def _strip_retry_metadata(params: dict | None) -> dict:
    if not params:
        return {}
    return {k: v for k, v in params.items() if k != _RETRY_COUNT_PARAM}


def _task_lock_name(task_name: str, key_concurrent: str | None) -> str:
    name = f"cron:{task_name}:{key_concurrent}" if key_concurrent else f"cron:{task_name}"
    # MySQL advisory lock names are limited to 64 characters.
    return name if len(name) <= 64 else hashlib.sha256(name.encode()).hexdigest()


def _acquire_task_lock(db: Session, *, task_name: str, key_concurrent: str | None) -> bool:
    try:
        lock_result = db.execute(
            text("SELECT GET_LOCK(:lock_name, 0)"),
            {"lock_name": _task_lock_name(task_name, key_concurrent)},
        ).scalar()
        return lock_result == 1
    except Exception:
        _log.exception("Error acquiring advisory lock for task %s", task_name)
        return False


def _release_task_lock(db: Session, *, task_name: str, key_concurrent: str | None):
    try:
        db.execute(
            text("SELECT RELEASE_LOCK(:lock_name)"),
            {"lock_name": _task_lock_name(task_name, key_concurrent)},
        )
    except Exception:
        _log.exception("Error releasing advisory lock for task %s", task_name)


def _schedule_retry_attempt(
    db: Session,
    *,
    task: CronTask,
    queue_row,
    retry_count: int,
    user_params: dict,
    error: Exception,
):
    if task.retry_policy is None or not isinstance(error, task.retry_policy.retry_on):
        return

    if retry_count >= task.retry_policy.max_retries:
        return

    execute_after = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
        seconds=task.retry_policy.retry_delay_seconds,
    )

    params = dict(user_params)
    params[_RETRY_COUNT_PARAM] = retry_count + 1

    db.execute(
        t_task_queue.insert().values(
            {
                "id": uuid.uuid4(),
                "execute_after": execute_after,
                "name": queue_row.name,
                "params": params,
                "key_concurrent": queue_row.key_concurrent,
                "key_dedup": queue_row.key_dedup,
            },
        ),
    )


task_registry: dict[str, CronTask] = dict()


def clear_task_registry():
    task_registry.clear()


def enqueue_task(
    db: Session | Connection,
    *,
    task_name: str,
    params: dict | None = None,
    execute_after: datetime.datetime | None = None,
    key_concurrent: str | None = None,
    key_dedup: str | None = None,
):
    """Enqueue in the caller's transaction. A rollback also discards the task."""
    if key_dedup:
        existing = db.execute(
            t_task_queue.select()
            .where(
                t_task_queue.c.name == task_name,
                t_task_queue.c.key_dedup == key_dedup,
            )
            .with_for_update(skip_locked=True),
        ).fetchall()
        if existing:
            db.execute(
                t_task_queue.delete().where(
                    t_task_queue.c.id.in_([row.id for row in existing]),
                ),
            )

    db.execute(
        t_task_queue.insert().values(
            {
                "id": uuid.uuid4(),
                "execute_after": execute_after if execute_after is not None else func.current_timestamp(),
                "name": task_name,
                "params": params or {},
                "key_concurrent": key_concurrent,
                "key_dedup": key_dedup,
            },
        ),
    )


def schedule_task(
    *,
    task_name: str,
    execute_after: datetime.datetime,
    params: dict | None = None,
    key_concurrent: str | None = None,
    key_dedup: str | None = None,
    settings: Settings,
):
    """
    Enqueue a task for ad-hoc execution.
    - key_dedup: if provided, any queued task with the same task_name and key_dedup is replaced
    - key_concurrent: if provided, acts as the concurrency group for locking
    """
    engine = None
    try:
        engine = create_null_pool_engine(settings=settings, isolation_level="READ COMMITTED")
        with engine.begin() as conn:
            enqueue_task(
                conn,
                task_name=task_name,
                execute_after=execute_after,
                params=params,
                key_concurrent=key_concurrent,
                key_dedup=key_dedup,
            )
    except Exception:
        _log.exception("error during schedule_task")
    finally:
        if engine is not None:
            engine.dispose()


def attach_task(
    handler: Callable,
    task_name: str,
    *,
    run: Callable | None = None,
    cron: str | None = None,
    retry_policy: TaskRetryPolicy | None = None,
    register_now: bool = False,
) -> None:
    """Attach a scheduler declaration to the function discovered by the extension scan."""
    task = CronTask(name=task_name, cron=cron, func=handler if run is None else run, retry_policy=retry_policy)

    def register():
        existing = task_registry.get(task.name)
        if existing is not None and existing is not task:
            raise RuntimeError(f"Duplicate task definition {task.name}")
        task_registry[task.name] = task

    # The declaration belongs to the module using the decorator.
    venusian.attach(handler, lambda scanner, name, ob: register(), depth=2)
    if register_now:
        register()


def cron_task(task_name: str, cron: str, *, retry_policy: TaskRetryPolicy | None = None):
    def decorate(func):
        attach_task(func, task_name, cron=cron, retry_policy=retry_policy)
        return func

    return decorate


def register_task(task_name: str, *, retry_policy: TaskRetryPolicy | None = None):
    """Declare an on-demand task that accepts a database session, queued parameters, or both."""

    def decorate(func):
        attach_task(func, task_name, retry_policy=retry_policy)
        return func

    return decorate


def loop_schedule_next_executions(settings: Settings, instance_name: str, cancelled_status: CancelledStatus):
    while True:
        if cancelled_status.is_cancelled:
            break

        engine = None
        try:
            engine = create_null_pool_engine(settings=settings, isolation_level="READ COMMITTED")
            with engine.connect() as conn:
                if is_master_instance(conn=conn, instance_name=instance_name):
                    schedule_next_executions(conn)
        except Exception:
            _log.exception("error during master election")
        finally:
            if engine is not None:
                engine.dispose()

        for i in range(0, _schedule_every):
            if not cancelled_status.is_cancelled:
                time.sleep(1.0)


def schedule_next_executions(conn: Connection):
    for task in list(task_registry.values()):
        task_next = task.next()
        if task_next is None:
            continue
        task_next_utc = to_timezone_naive_in_utc(task_next)

        db_next_run = conn.execute(
            t_task_queue.select().where(
                t_task_queue.c.name == task.name,
            ),
        ).fetchone()
        if db_next_run is None:
            _log.debug(f"Scheduling task {task.name} at {str(task_next_utc)}")
            conn.execute(
                t_task_queue.insert().values(
                    {
                        "execute_after": task_next_utc,
                        "name": task.name,
                        "params": dict(),
                        "key_concurrent": None,
                        "key_dedup": None,
                    }
                ),
            )
        elif db_next_run.execute_after >= dt_in_aware(minutes=5) and to_timezone_naive_in_utc(db_next_run.execute_after) != task_next_utc:
            _log.debug(f"Update existing task schedule {task.name} at {str(task_next_utc)}")
            conn.execute(
                t_task_queue.update()
                .values(
                    {
                        "execute_after": task_next_utc,
                        "name": task.name,
                        "params": dict(),
                        "key_concurrent": None,
                        "key_dedup": None,
                    }
                )
                .where(
                    t_task_queue.c.name == task.name,
                )
            )
        conn.commit()


@cron_task(task_name="ts_schedule_cleanup", cron="1 * * * *")
def schedule_cleanup(db: Session):
    db.execute(
        t_task_results.delete().where(
            t_task_results.c.executed_at <= dt_ago_naive(**_keep_task_results),
        )
    )
    db.commit()


def loop_worker(settings: Settings, cancelled_status: CancelledStatus):
    while True:
        if cancelled_status.is_cancelled:
            break

        try_again = True
        while try_again:
            engine = None

            if cancelled_status.is_cancelled:
                break

            try:
                engine = create_null_pool_engine(settings=settings, isolation_level="READ COMMITTED")
                # we use read committed with "for update" selects to achieve consistency;
                # REPEATABLE_READ would also work, but leads to a lot of logged errors (which are okay)
                # (https://vladmihalcea.com/a-beginners-guide-to-database-locking-and-the-lost-update-phenomena/)
                with engine.connect() as conn:
                    db = Session(bind=conn)
                    try_again = run_worker(settings, db)

            except OperationalError:
                _log.exception("Error while running worker")
                try_again = True
            except Exception:
                _log.exception("Error while running worker")
                try_again = False
            finally:
                if engine is not None:
                    engine.dispose()

        for i in range(0, _worker_idle_sleep_seconds):
            if not cancelled_status.is_cancelled:
                time.sleep(1.0)


def _task_error_log(error: Exception) -> str:
    # MySQL TEXT holds at most 65,535 bytes. Keep both the stack and the final exception.
    detail = "".join(traceback.format_exception(error)).encode("utf-8", errors="backslashreplace")
    limit = 65_535
    if len(detail) <= limit:
        return detail.decode("utf-8")
    marker = "\n... traceback truncated ...\n"
    half = (limit - len(marker)) // 2
    return detail[:half].decode("utf-8", errors="ignore") + marker + detail[-half:].decode("utf-8", errors="ignore")


def run_worker(settings, db: Session):
    has_found_task = False

    db_next_run = db.execute(
        t_task_queue.select()
        .with_for_update(skip_locked=True)
        .where(
            t_task_queue.c.execute_after <= text("CURRENT_TIMESTAMP"),
            # Another application version may own a queued handler.
            t_task_queue.c.name.in_(list(task_registry)),
        )
        .order_by(text("rand()"))
        .limit(1),
    ).fetchone()

    if db_next_run is not None:
        has_found_task = True

        task: CronTask = task_registry[db_next_run.name]
        raw_params = db_next_run.params or {}
        retry_count = _get_retry_count_from_params(raw_params)
        user_params = _strip_retry_metadata(raw_params)
        is_retry_attempt = retry_count > 0

        lock_acquired = _acquire_task_lock(
            db=db,
            task_name=task.name,
            key_concurrent=db_next_run.key_concurrent,
        )

        try:
            if not lock_acquired:
                delay_until = datetime.datetime.now(datetime.timezone.utc) + (task.minimum_interval or datetime.timedelta(seconds=_worker_idle_sleep_seconds))
                db.execute(
                    t_task_queue.update().where(t_task_queue.c.id == db_next_run.id).values(execute_after=delay_until),
                )
                db.commit()
                return True

            db.execute(
                t_task_queue.delete().where(t_task_queue.c.id == db_next_run.id),
            )

            # Ensure cron tasks cannot run more frequently than their cron expression allows
            delay_until = None
            if not is_retry_attempt:
                delay_until = _next_allowed_execution(db=db, task=task)

            if delay_until is not None:
                _log.warning(
                    "Skipping execution of %s; last run was too recent. Next allowed run at %s",
                    task.name,
                    delay_until.isoformat(),
                )
                db.execute(
                    t_task_queue.insert().values(
                        {
                            "id": db_next_run.id,
                            "execute_after": delay_until,
                            "name": db_next_run.name,
                            "params": db_next_run.params,
                            "key_concurrent": db_next_run.key_concurrent,
                            "key_dedup": db_next_run.key_dedup,
                        }
                    ),
                )
                db.commit()
                return True

            kw = dict()
            task_db_session = None

            if "db" in inspect.signature(task.func).parameters:
                task_db_session = SessionLocal()
                kw["db"] = task_db_session

            if "params" in inspect.signature(task.func).parameters:
                kw["params"] = user_params

            error_log = None
            execution_timestamp = db_next_run.execute_after or datetime.datetime.now(datetime.timezone.utc)

            result = {}
            try:
                result = task.func(**kw)
            except Exception as error:
                _log.exception(f"Executing task failed (name: {task.name})")
                error_log = _task_error_log(error)
                _schedule_retry_attempt(
                    db,
                    task=task,
                    queue_row=db_next_run,
                    retry_count=retry_count,
                    user_params=user_params,
                    error=error,
                )
            finally:
                if task_db_session is not None:
                    task_db_session.close()

                db.execute(
                    t_task_results.insert().values(
                        {
                            "id": db_next_run.id,
                            "name": db_next_run.name,
                            "executed_at": execution_timestamp,
                            "params": db_next_run.params,
                            "result": result,
                            "error_log": error_log or "",
                            "is_error": error_log is not None,
                            "key_concurrent": db_next_run.key_concurrent,
                            "key_dedup": db_next_run.key_dedup,
                        }
                    ),
                )
        finally:
            if lock_acquired:
                _release_task_lock(
                    db=db,
                    task_name=task.name,
                    key_concurrent=db_next_run.key_concurrent,
                )

    db.commit()

    return has_found_task
