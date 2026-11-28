# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Register projections and maintain their derived rows from stored workflow state."""

from __future__ import annotations

import datetime
import logging
import re
import time
import traceback
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, exists, func, inspect, select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from actidoo_wfe.database import is_lock_unavailable
from actidoo_wfe.helpers.bff_table import BFFTable, BffTableQuerySchemaBase, PaginatedData
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.wf.exceptions import ProjectionNotFoundError, WorkflowInstanceBusyException
from actidoo_wfe.wf.models import DataProjection, DataProjectionRun, DataProjectionState, WorkflowInstance, workflow_view_instances
from actidoo_wfe.wf.types import ProjectionFreshness, WorkflowInstanceState
from actidoo_wfe.wf.views import load_instance_state

log = logging.getLogger(__name__)

PENDING, FAILED, CURRENT = "pending", "failed", "current"
# What became of an attempt to bring a projection up to date for one workflow instance.
PUBLISHED, OUTDATED, BUSY, GONE = "published", "outdated", "busy", "gone"
REBUILDING, UPDATING, UP_TO_DATE = "rebuilding", "updating", "up_to_date"

# How long one sweep works before it gives way to the next.
SWEEP_SECONDS = 20
# The updates a sweep takes of one projection before it turns to the next.
PORTION = 100
# A rebuild asks for no further instances while this many updates of its projection are waiting.
REBUILD_BACKLOG = 200
# The attempts an update gets before it waits for an operator or a new change of its instance.
MAX_ATTEMPTS = 3
# The runs a cleanup of the history removes in one transaction.
CLEANUP_PORTION = 1000
# The characters kept of the detail of a failed run: the end of the traceback.
DETAIL_LENGTH = 4000

_RETRY_AFTER = (datetime.timedelta(minutes=1), datetime.timedelta(minutes=10))

_NAME = re.compile(r"[a-z][a-z0-9_]*")


# eq=False: a descriptor is compared and hashed by identity, like a data source's.
@dataclass(frozen=True, eq=False)
class ProjectionDescriptor:
    name: str
    # The workflow whose instances are projected.
    workflow: str
    # Raised by the developer whenever the function derives something else than before.
    revision: int
    # The mapped classes of the tables the projection writes.
    tables: tuple[type, ...]
    # (state) -> rows: instances of ``tables`` that describe one workflow instance.
    project: Callable


class ProjectionRegistry:
    def __init__(self) -> None:
        self._projections: dict[str, ProjectionDescriptor] = {}

    def register(self, descriptor: ProjectionDescriptor) -> None:
        existing = self._projections.get(descriptor.name)
        if existing is not None:
            if existing.project is not descriptor.project:
                raise ValueError(f"Projection '{descriptor.name}' is already registered with another function ({existing.project.__module__}.{existing.project.__qualname__})")
            return
        for other in self._projections.values():
            shared = [table.__name__ for table in descriptor.tables if table in other.tables]
            if shared:
                # Publishing replaces the rows of an instance, so two projections would delete each other's.
                raise ValueError(f"Projection '{descriptor.name}': {', '.join(shared)} already belongs to the projection '{other.name}'.")
        self._projections[descriptor.name] = descriptor

    def get(self, name: str) -> ProjectionDescriptor:
        try:
            return self._projections[name]
        except KeyError:
            raise ProjectionNotFoundError(name, sorted(self._projections)) from None

    def all(self) -> list[ProjectionDescriptor]:
        return list(self._projections.values())

    def of_workflow(self, workflow_name: str) -> list[ProjectionDescriptor]:
        return [projection for projection in self._projections.values() if projection.workflow == workflow_name]

    def validate(self, *, workflow_exists: Callable[[str], bool]) -> list[str]:
        """An error for every projection of a workflow that does not exist. Run once every workflow is known."""
        return [f"Projection '{projection.name}' names the unknown workflow '{projection.workflow}'." for projection in self._projections.values() if not workflow_exists(projection.workflow)]

    def clear(self) -> None:
        self._projections.clear()


projection_registry = ProjectionRegistry()


def create_registered_projection_tables(engine) -> None:
    """Create the tables of all registered projections (idempotent).

    Dev/test only: the bundled demo projection has no Alembic migration. Real
    extensions ship migrations for their tables. Callers must gate this on
    ``settings.show_test_workflows`` so it never runs in production.
    """
    for projection in projection_registry.all():
        for model in projection.tables:
            model.__table__.create(bind=engine, checkfirst=True)


def _check_table(name: str, model: type) -> None:
    """A table of a projection holds rows per workflow instance and loses them with the instance."""
    table = getattr(model, "__table__", None)
    if table is None:
        raise ValueError(f"Projection '{name}': {model!r} is no mapped table.")
    if [column.name for column in table.primary_key.columns] != ["workflow_instance_id", "row_key"]:
        raise ValueError(f"Projection '{name}': the primary key of '{table.name}' must be (workflow_instance_id, row_key). Use ProjectionMixin.")
    cascades = any(key.target_fullname == "workflow_instances.id" and key.ondelete == "CASCADE" for key in table.c.workflow_instance_id.foreign_keys)
    if not cascades:
        raise ValueError(f"Projection '{name}': '{table.name}.workflow_instance_id' must reference workflow_instances.id with ON DELETE CASCADE. Use ProjectionMixin.")


def register_projection(*, name: str, workflow: str, revision: int, tables: Sequence[type]):
    """Register a function that derives rows from the stored state of a workflow instance.

    The function receives the state of one instance of ``workflow`` and returns
    the rows that describe it: instances of the classes in ``tables``, each with
    a ``row_key``. The engine keeps the tables up to date in the background::

        @register_projection(name="expense_facts", workflow="ExpenseApproval", revision=1, tables=[ExpenseFact])
        def expense_facts(state: WorkflowInstanceState) -> list[ExpenseFact]:
            return [ExpenseFact(row_key="expense", amount=state.data.get("amount"), status=state.status)]

    The function is pure: it reads nothing but the state it is given. Raise
    ``revision`` whenever it derives something else than before; the engine then
    builds the rows of every instance anew.
    """
    if not _NAME.fullmatch(name):
        raise ValueError(f"Projection '{name}': the name must start with a lowercase letter and hold lowercase letters, digits and underscores only.")
    if not isinstance(revision, int) or revision < 1:
        raise ValueError(f"Projection '{name}': the revision is a whole number from 1.")
    if not tables:
        raise ValueError(f"Projection '{name}' must name the tables it writes.")
    for model in tables:
        _check_table(name, model)

    def decorator(function: Callable) -> Callable:
        projection_registry.register(ProjectionDescriptor(name=name, workflow=workflow, revision=revision, tables=tuple(tables), project=function))
        return function

    return decorator


def retry_delay(attempts: int) -> datetime.timedelta | None:
    """How long a failed update waits for its next attempt; ``None`` once it had all of them."""
    if attempts >= MAX_ATTEMPTS:
        return None
    return _RETRY_AFTER[min(attempts, len(_RETRY_AFTER)) - 1]


def describe_error(error: BaseException) -> str:
    """The error in one line, as an operator reads it in a list."""
    return f"{type(error).__name__}: {error}".replace("\n", " ")[:500]


def _now() -> datetime.datetime:
    """The time in whole seconds, as the tables keep it. With its fraction, a time
    just stored would be rounded and could lie ahead of the clock."""
    return dt_now_naive().replace(microsecond=0)


def _request(db: Session, instances: list[tuple[uuid.UUID, int]], projections: list[str]) -> None:
    """Asks the projections to show these instances at these revisions.

    There is one row per projection and instance. Asking again raises the
    revision in that row and gives the update all its attempts back; it adds no
    second piece of work.
    """
    now = _now()
    asked = insert(DataProjectionState).values(
        [
            {"workflow_instance_id": instance_id, "projection": projection, "status": PENDING, "requested_revision": revision, "pending_since": now, "next_attempt_at": now, "attempts": 0}
            for instance_id, revision in instances
            for projection in projections
        ]
    )
    state = DataProjectionState.__table__.c
    db.execute(
        asked.on_duplicate_key_update(
            status=PENDING,
            requested_revision=func.greatest(state.requested_revision, asked.inserted.requested_revision),
            # An update that is waiting already keeps the time it has been waiting since.
            pending_since=func.coalesce(state.pending_since, asked.inserted.pending_since),
            next_attempt_at=asked.inserted.next_attempt_at,
            attempts=0,
        )
    )


def request_updates(db: Session, instance_id: uuid.UUID, workflow_name: str) -> None:
    """Notes that the projections of a workflow instance are to follow its change.

    Runs in the transaction that stores the instance: the note is there if and
    only if the change is. No code of a projection runs here.
    """
    projections = projection_registry.of_workflow(workflow_name)
    if projections:
        revision = db.scalar(select(WorkflowInstance.revision).where(WorkflowInstance.id == instance_id))
        _request(db, [(instance_id, revision)], [projection.name for projection in projections])


def sync_projections(db: Session) -> None:
    """Makes the database know every registered projection and its revision.

    A projection that is new, and one whose revision was raised, has its rows
    built anew for every workflow instance. A lower revision than the database
    knows changes nothing: a process with an older definition leaves the work to
    those that know the current one.
    """
    now = _now()
    known = DataProjection.__table__.c
    for projection in projection_registry.all():
        db.execute(
            insert(DataProjection)
            .values(name=projection.name, workflow_name=projection.workflow, revision=projection.revision, rebuild_started_at=now)
            # Another process may have been first; its row stays.
            .on_duplicate_key_update(name=known.name)
        )
        db.execute(
            update(DataProjection)
            .where(DataProjection.name == projection.name, DataProjection.revision < projection.revision)
            .values(workflow_name=projection.workflow, revision=projection.revision, rebuild_started_at=now, rebuild_finished_at=None, rebuild_position=None)
        )
    db.commit()


def lock_instance_revision(db: Session, instance_id: uuid.UUID) -> int | None:
    """The revision of the instance, held against a further store until the transaction ends.

    ``None`` if there is no such instance. Raises ``WorkflowInstanceBusyException``
    while someone else is storing it.
    """
    try:
        return db.scalar(select(WorkflowInstance.revision).where(WorkflowInstance.id == instance_id).with_for_update(read=True, nowait=True))
    except OperationalError as error:
        if is_lock_unavailable(error):
            raise WorkflowInstanceBusyException(instance_id) from error
        raise


def lock_following_instances(db: Session, workflow_name: str, after: uuid.UUID | None, limit: int) -> tuple[list[tuple[uuid.UUID, int]], bool]:
    """Up to ``limit`` instances of the workflow that follow ``after`` by id, each with its revision.

    They are held against a store until the transaction ends. It stops before the
    first instance that someone else is storing. The second value tells whether
    instances follow after these.
    """
    following = select(WorkflowInstance.id, WorkflowInstance.revision).where(WorkflowInstance.name == workflow_name).order_by(WorkflowInstance.id).limit(limit)
    if after is not None:
        following = following.where(WorkflowInstance.id > after)
    expected = [row.id for row in db.execute(following)]
    free = {row.id: row.revision for row in db.execute(following.with_for_update(read=True, skip_locked=True))}
    locked = []
    for expected_id in expected:
        # Whoever stores this one right now may yet roll back, so it is not passed over.
        if expected_id not in free:
            break
        locked.append((expected_id, free[expected_id]))
    return locked, len(expected) == limit or len(locked) < len(expected)


def count_instances(db: Session, workflow_name: str, up_to: uuid.UUID | None = None) -> int:
    """The number of instances of the workflow, or of those up to this id."""
    counted = select(func.count()).select_from(WorkflowInstance).where(WorkflowInstance.name == workflow_name)
    if up_to is not None:
        counted = counted.where(WorkflowInstance.id <= up_to)
    return db.scalar(counted) or 0


def _feed_rebuild(db: Session, projection: ProjectionDescriptor) -> int:
    """Asks the projection to show the next workflow instances of its rebuild; returns how many.

    A rebuild goes through the instances of the workflow by id, a portion at a
    time, and remembers how far it got. It asks for no more while enough updates
    of the projection are waiting: the changes of today are not to queue behind
    the instances of last year.
    """
    known = db.get(DataProjection, projection.name)
    if known is None or known.rebuild_finished_at is not None:
        db.rollback()
        return 0
    state = DataProjectionState
    if db.scalar(select(func.count()).select_from(state).where(state.projection == projection.name, state.status == PENDING)) >= REBUILD_BACKLOG:
        db.rollback()
        return 0

    instances, more = lock_following_instances(db, projection.workflow, known.rebuild_position, PORTION)
    if instances:
        _request(db, instances, [projection.name])
    db.execute(
        update(DataProjection)
        # Unless the rebuild was started anew meanwhile: then it begins at the front again.
        .where(DataProjection.name == projection.name, DataProjection.rebuild_started_at == known.rebuild_started_at, DataProjection.rebuild_finished_at.is_(None))
        .values(rebuild_position=instances[-1][0] if instances else known.rebuild_position, rebuild_finished_at=None if more else _now())
    )
    db.commit()
    return len(instances)


def _derive(projection: ProjectionDescriptor, state: WorkflowInstanceState) -> dict[type, dict[str, dict]]:
    """The rows the function of the projection derives from the state, by table and row key."""
    derived: dict[type, dict[str, dict]] = {model: {} for model in projection.tables}
    for row in projection.project(state) or ():
        model = type(row)
        if model not in derived:
            raise ValueError(f"The projection returned a row of {model.__name__}, which is none of its tables.")
        values = {attribute.columns[0].name: getattr(row, attribute.key) for attribute in inspect(model).column_attrs}
        values["workflow_instance_id"] = state.id
        if not values["row_key"]:
            raise ValueError(f"The projection returned a row of {model.__name__} without a row_key.")
        if values["row_key"] in derived[model]:
            raise ValueError(f"The projection returned two rows of {model.__name__} with the row_key '{values['row_key']}'.")
        derived[model][values["row_key"]] = values
    return derived


def _claim(db: Session, projection: str, instance_id: uuid.UUID, *, nowait: bool) -> DataProjectionState | None:
    """What is asked of the projection for the instance, held until the transaction ends."""
    state = DataProjectionState
    return db.execute(select(state).where(state.workflow_instance_id == instance_id, state.projection == projection).with_for_update(nowait=nowait)).scalar_one_or_none()


def _milliseconds_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _definition_revision(db: Session, name: str) -> int | None:
    # A deployment may activate a new definition while a worker is computing.
    # Hold the definition through the commit that records this outcome.
    return db.scalar(select(DataProjection.revision).where(DataProjection.name == name).with_for_update())


def _publish(db: Session, projection: ProjectionDescriptor, state: WorkflowInstanceState, derived: dict[type, dict[str, dict]], started: float) -> str:
    """Replaces the rows of the instance and records what they describe, in one transaction.

    Only if the rows still describe what is stored: the instance is held against
    a further store, and both its revision and the revision of the definition
    must be what the rows were derived from. Otherwise nothing is written and the
    update stays asked for.
    """
    revision = lock_instance_revision(db, state.id)
    asked = _claim(db, projection.name, state.id, nowait=True)
    if revision is None or asked is None:
        db.rollback()
        return GONE
    if revision != state.revision or _definition_revision(db, projection.name) != projection.revision:
        db.rollback()
        return OUTDATED

    for model, rows in derived.items():
        table = model.__table__
        of_instance = table.c.workflow_instance_id == state.id
        published = {row["row_key"]: dict(row) for row in db.execute(select(table).where(of_instance)).mappings()}
        for row_key in published.keys() - rows.keys():
            db.execute(delete(table).where(of_instance, table.c.row_key == row_key))
        for row_key, values in rows.items():
            if row_key not in published:
                db.execute(table.insert().values(values))
            elif published[row_key] != values:
                db.execute(update(table).where(of_instance, table.c.row_key == row_key).values(values))

    now = _now()
    asked.status, asked.pending_since, asked.next_attempt_at, asked.attempts, asked.error = CURRENT, None, None, 0, None
    asked.processed_revision, asked.processed_projection_revision, asked.processed_at, asked.last_attempt_at = revision, projection.revision, now, now
    db.add(
        DataProjectionRun(
            projection=projection.name,
            workflow_instance_id=state.id,
            outcome=PUBLISHED,
            workflow_revision=revision,
            projection_revision=projection.revision,
            finished_at=now,
            duration_ms=_milliseconds_since(started),
            row_count=sum(len(rows) for rows in derived.values()),
        )
    )
    db.execute(update(DataProjection).where(DataProjection.name == projection.name).values(last_success_at=now))
    db.commit()
    return PUBLISHED


def _record_failure(db: Session, projection: ProjectionDescriptor, state: WorkflowInstanceState, error: Exception, started: float) -> str:
    """Counts the failed attempt and sets the time of the next one, or gives up.

    What was published before stays as it is.
    """
    now = _now()
    asked = _claim(db, projection.name, state.id, nowait=False)
    if asked is None:
        db.rollback()
        return GONE
    db.add(
        DataProjectionRun(
            projection=projection.name,
            workflow_instance_id=state.id,
            outcome=FAILED,
            workflow_revision=state.revision,
            projection_revision=projection.revision,
            finished_at=now,
            duration_ms=_milliseconds_since(started),
            detail="".join(traceback.format_exception(error))[-DETAIL_LENGTH :],
        )
    )
    # A superseded attempt remains in history under its own revisions.
    if asked.status != PENDING or asked.requested_revision != state.revision or _definition_revision(db, projection.name) != projection.revision:
        db.commit()
        return OUTDATED
    asked.attempts += 1
    asked.last_attempt_at = now
    asked.error = describe_error(error)
    delay = retry_delay(asked.attempts)
    if delay is None:
        asked.status, asked.next_attempt_at = FAILED, None
    else:
        asked.next_attempt_at = now + delay
    db.commit()
    return FAILED


def update_projection(db: Session, projection: ProjectionDescriptor, instance_id: uuid.UUID) -> str:
    """Brings the rows of a projection up to date for one workflow instance.

    Returns what became of it: ``published``; ``failed``; ``outdated`` if the
    instance or the definition changed meanwhile, so that the update stays asked
    for; ``busy`` if the instance is being stored right now; ``gone`` if there
    is no such instance any more.
    """
    started = time.monotonic()
    state = load_instance_state(db, instance_id)
    # The function runs outside any transaction: it holds no lock and keeps no snapshot open.
    db.rollback()
    if state is None:
        return GONE
    try:
        derived = _derive(projection, state)
        return _publish(db, projection, state, derived, started)
    except WorkflowInstanceBusyException:
        db.rollback()
        return BUSY
    except Exception as error:  # noqa: BLE001 - whatever the function of an extension raises is the failure to record
        db.rollback()
        if isinstance(error, OperationalError) and is_lock_unavailable(error):
            return BUSY
        log.warning("Projection '%s' failed for the workflow instance %s: %s", projection.name, instance_id, describe_error(error))
        return _record_failure(db, projection, state, error, started)


def _due(db: Session, projection: str, limit: int, left_out: set[uuid.UUID]) -> list[uuid.UUID]:
    """The instances whose update of the projection is due, those waiting longest first."""
    state = DataProjectionState
    due = (
        select(state.workflow_instance_id).where(state.projection == projection, state.status == PENDING, state.next_attempt_at <= _now()).order_by(state.next_attempt_at).limit(limit + len(left_out))
    )
    return [instance_id for instance_id in db.scalars(due) if instance_id not in left_out][:limit]


def sweep(db: Session, *, seconds: float = SWEEP_SECONDS) -> dict[str, int]:
    """Works off what is asked of the projections, for a limited time.

    It goes round the projections and takes a portion of each, so that none of
    them holds up the others. Returns how many updates ended in which way.
    """
    deadline = time.monotonic() + seconds
    outcomes: Counter[str] = Counter()
    # What cannot be had in this sweep: an instance that is being stored, an update that broke.
    left_out: dict[str, set[uuid.UUID]] = {}
    moved = True
    while moved and time.monotonic() < deadline:
        moved = False
        for projection in projection_registry.all():
            known_revision = db.scalar(select(DataProjection.revision).where(DataProjection.name == projection.name))
            db.rollback()
            if known_revision != projection.revision:
                continue
            if _feed_rebuild(db, projection):
                moved = True
            for instance_id in _due(db, projection.name, PORTION, left_out.setdefault(projection.name, set())):
                try:
                    outcome = update_projection(db, projection, instance_id)
                except Exception:
                    log.exception("Updating the projection '%s' broke for the workflow instance %s", projection.name, instance_id)
                    db.rollback()
                    outcome = "broken"
                outcomes[outcome] += 1
                if outcome in (BUSY, "broken"):
                    left_out[projection.name].add(instance_id)
                else:
                    moved = True
                if time.monotonic() >= deadline:
                    break
            db.rollback()
    return dict(outcomes)


def clean_history(db: Session, *, days: int, rows: int) -> int:
    """Removes the runs that are too old, that are too many, or whose workflow instance is gone; returns how many.

    Only the history of finished attempts goes. What is asked of a projection,
    what failed and what is published stay as they are.
    """
    run = DataProjectionRun
    removed = 0

    def remove(chosen) -> None:
        nonlocal removed
        while ids := db.scalars(chosen.limit(CLEANUP_PORTION)).all():
            db.execute(delete(run).where(run.id.in_(ids)))
            db.commit()
            removed += len(ids)

    remove(select(run.id).where(run.finished_at < _now() - datetime.timedelta(days=days)))
    # The newest run that is one too many, and with it all before it.
    one_too_many = db.scalar(select(run.id).order_by(run.id.desc()).offset(rows).limit(1))
    if one_too_many is not None:
        remove(select(run.id).where(run.id <= one_too_many))
    instances = workflow_view_instances
    remove(select(run.id).outerjoin(instances, instances.c.id == run.workflow_instance_id).where(instances.c.id.is_(None)))
    db.rollback()
    return removed


def retry(db: Session, projection: str, instance_id: uuid.UUID | None = None) -> int:
    """Gives the updates that gave up all their attempts back; returns how many.

    Those of one workflow instance, or all that failed for the projection.
    """
    state = DataProjectionState
    failed = select(state.workflow_instance_id).where(state.projection == projection, state.status == FAILED)
    if instance_id is not None:
        failed = failed.where(state.workflow_instance_id == instance_id)
    retried = 0
    for failed_id in db.scalars(failed).all():
        # One row at a time by its key, and only if it still is as it was read.
        again = update(state).where(state.workflow_instance_id == failed_id, state.projection == projection, state.status == FAILED)
        retried += db.execute(again.values(status=PENDING, attempts=0, next_attempt_at=_now())).rowcount
        db.commit()
    return retried


def request_rebuild(db: Session, projection: str) -> bool:
    """Has the rows of the projection built anew for every workflow instance.

    Returns ``False`` if a rebuild is under way already: the request then merges
    with it.
    """
    finished = update(DataProjection).where(DataProjection.name == projection, DataProjection.rebuild_finished_at.is_not(None))
    started = db.execute(finished.values(rebuild_started_at=_now(), rebuild_finished_at=None, rebuild_position=None)).rowcount
    db.commit()
    return bool(started)


def check(db: Session, projection: ProjectionDescriptor) -> tuple[int, list[tuple[uuid.UUID, str]]]:
    """Runs the function of the projection for every instance of its workflow and writes nothing.

    Returns how many instances it went through, and those for which the function
    failed, each with its error. For trying a definition before it goes live.
    """
    instances = workflow_view_instances
    of_workflow = select(instances.c.id).where(instances.c.workflow_name == projection.workflow).order_by(instances.c.id).limit(PORTION)
    checked, failed, last = 0, [], None
    while portion := db.scalars(of_workflow if last is None else of_workflow.where(instances.c.id > last)).all():
        for instance_id in portion:
            state = load_instance_state(db, instance_id)
            if state is None:
                continue
            checked += 1
            try:
                _derive(projection, state)
            except Exception as error:  # noqa: BLE001 - whatever the function raises is what the check reports
                failed.append((instance_id, describe_error(error)))
        last = portion[-1]
        db.rollback()
    return checked, failed


def _status(db: Session, name: str, known: DataProjection | None) -> str:
    """Being rebuilt, behind for some workflow instances, or up to date."""
    if known is None or known.rebuild_finished_at is None:
        return REBUILDING
    state = DataProjectionState
    behind = exists().where(state.projection == name, state.status.in_((PENDING, FAILED)))
    return UPDATING if db.scalar(select(behind)) else UP_TO_DATE


def freshness(db: Session, names: Sequence[str]) -> list[ProjectionFreshness]:
    """How current each of these projections is, for who shows what they hold."""
    known = {projection.name: projection for projection in db.scalars(select(DataProjection).where(DataProjection.name.in_(names)))} if names else {}
    return [ProjectionFreshness(name=name, status=_status(db, name, known.get(name))) for name in names]


@dataclass(frozen=True)
class ProjectionStatus:
    """A registered projection as an operator sees it."""

    name: str
    workflow: str
    # The revision the background work goes by; ``None`` until the application started with the projection.
    revision: int | None
    # rebuilding, updating or up_to_date
    status: str
    rebuild_started_at: datetime.datetime | None
    rebuild_finished_at: datetime.datetime | None
    # How many workflow instances the rebuild has asked for, and how many there are.
    rebuilt: int
    instances: int
    # The updates that wait, the oldest of them, and those that gave up.
    pending: int
    oldest_pending_since: datetime.datetime | None
    failed: int
    last_success_at: datetime.datetime | None


def overview(db: Session) -> list[ProjectionStatus]:
    """Every registered projection with what is waiting, what failed and how far its rebuild is."""
    state = DataProjectionState
    statuses = []
    for projection in sorted(projection_registry.all(), key=lambda registered: registered.name):
        known = db.get(DataProjection, projection.name)
        waiting = {
            row.status: row
            for row in db.execute(
                select(state.status, func.count().label("number"), func.min(state.pending_since).label("since"))
                .where(state.projection == projection.name, state.status.in_((PENDING, FAILED)))
                .group_by(state.status)
            )
        }
        instances = count_instances(db, projection.workflow)
        rebuilding = known is None or known.rebuild_finished_at is None
        position = known.rebuild_position if known is not None else None
        statuses.append(
            ProjectionStatus(
                name=projection.name,
                workflow=projection.workflow,
                revision=known.revision if known is not None else None,
                status=REBUILDING if rebuilding else UPDATING if waiting else UP_TO_DATE,
                rebuild_started_at=known.rebuild_started_at if known is not None else None,
                rebuild_finished_at=known.rebuild_finished_at if known is not None else None,
                rebuilt=(count_instances(db, projection.workflow, up_to=position) if position is not None else 0) if rebuilding else instances,
                instances=instances,
                pending=waiting[PENDING].number if PENDING in waiting else 0,
                oldest_pending_since=waiting[PENDING].since if PENDING in waiting else None,
                failed=waiting[FAILED].number if FAILED in waiting else 0,
                last_success_at=known.last_success_at if known is not None else None,
            )
        )
    return statuses


def failures(db: Session, projection: str, bff_table_request_params: BffTableQuerySchemaBase) -> PaginatedData:
    """The workflow instances for which the projection gave up, the latest failure first."""
    state = DataProjectionState
    return BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=select(state).where(state.projection == projection, state.status == FAILED),
        field_to_dbfield_map={},
        default_order_by=[state.last_attempt_at.desc()],
    ).get_paginated_data()


def latest_failures(db: Session, projection: str, limit: int) -> list[DataProjectionState]:
    """The same, as a plain list of the latest ones."""
    state = DataProjectionState
    return list(db.scalars(select(state).where(state.projection == projection, state.status == FAILED).order_by(state.last_attempt_at.desc()).limit(limit)))


def runs(db: Session, projection: str, bff_table_request_params: BffTableQuerySchemaBase) -> PaginatedData:
    """The history of the projection: its finished attempts, the newest first."""
    run = DataProjectionRun
    return BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=select(run).where(run.projection == projection),
        field_to_dbfield_map={},
        default_order_by=[run.id.desc()],
    ).get_paginated_data()
