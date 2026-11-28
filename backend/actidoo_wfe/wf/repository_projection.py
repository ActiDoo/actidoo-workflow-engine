# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Persist projection targets, derived rows and processing history."""

from __future__ import annotations

import datetime
import time
import traceback
import uuid
from collections.abc import Callable, Sequence

from sqlalchemy import delete, exists, func, literal_column, select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from actidoo_wfe.database import is_lock_unavailable
from actidoo_wfe.helpers.bff_table import BFFTable, BffTableQuerySchemaBase, PaginatedData
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.wf.exceptions import WorkflowInstanceBusyException
from actidoo_wfe.wf.models import DataProjection, DataProjectionRun, DataProjectionState, WorkflowInstance, workflow_view_instances
from actidoo_wfe.wf.types import ProjectionDescriptor, ProjectionFreshness, ProjectionStatus, WorkflowInstanceState

PENDING, FAILED, CURRENT = "pending", "failed", "current"
# What became of an attempt to bring a projection up to date for one workflow instance.
PUBLISHED, OUTDATED, BUSY, GONE = "published", "outdated", "busy", "gone"
REBUILDING, UPDATING, UP_TO_DATE = "rebuilding", "updating", "up_to_date"

# The runs a cleanup of the history removes in one transaction.
CLEANUP_PORTION = 1000
# The characters kept of the detail of a failed run: the end of the traceback.
DETAIL_LENGTH = 4000


def _now() -> datetime.datetime:
    """The time in whole seconds, as the tables keep it. With its fraction, a time
    just stored would be rounded and could lie ahead of the clock."""
    return dt_now_naive().replace(microsecond=0)


def request(db: Session, instances: list[tuple[uuid.UUID, int]], projections: list[str]) -> None:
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


def sync_projections(db: Session, projections: Sequence[ProjectionDescriptor]) -> None:
    """Makes the database know every registered projection and its revision.

    A projection that is new, and one whose revision was raised, has its rows
    built anew for every workflow instance. A lower revision than the database
    knows changes nothing: a process with an older definition leaves the work to
    those that know the current one.
    """
    now = _now()
    known = DataProjection.__table__.c
    for projection in projections:
        db.execute(
            insert(DataProjection)
            .values(name=projection.name, workflow_name=projection.workflow, revision=projection.revision, rebuild_started_at=now)
            # Another process may have been first; its row stays.
            .on_duplicate_key_update(name=known.name)
        )
        bound_workflow = db.scalar(select(known.workflow_name).where(known.name == projection.name).with_for_update())
        if bound_workflow != projection.workflow:
            db.rollback()
            raise ValueError(f"Projection '{projection.name}' belongs to workflow '{bound_workflow}'. Use a new projection name for '{projection.workflow}'.")
        db.execute(
            update(DataProjection)
            .where(DataProjection.name == projection.name, DataProjection.revision < projection.revision)
            .values(revision=projection.revision, rebuild_started_at=now, rebuild_finished_at=None, rebuild_position=None)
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


def feed_rebuild(db: Session, projection: ProjectionDescriptor, portion: int, backlog: int) -> int:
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
    if db.scalar(select(func.count()).select_from(state).where(state.projection == projection.name, state.status == PENDING)) >= backlog:
        db.rollback()
        return 0

    instances, more = lock_following_instances(db, projection.workflow, known.rebuild_position, portion)
    if instances:
        request(db, instances, [projection.name])
    db.execute(
        update(DataProjection)
        # Unless the rebuild was started anew meanwhile: then it begins at the front again.
        .where(DataProjection.name == projection.name, DataProjection.rebuild_started_at == known.rebuild_started_at, DataProjection.rebuild_finished_at.is_(None))
        .values(rebuild_position=instances[-1][0] if instances else known.rebuild_position, rebuild_finished_at=None if more else _now())
    )
    db.commit()
    return len(instances)


def _claim(db: Session, projection: str, instance_id: uuid.UUID, *, nowait: bool) -> DataProjectionState | None:
    """What is asked of the projection for the instance, held until the transaction ends."""
    state = DataProjectionState
    return db.execute(select(state).where(state.workflow_instance_id == instance_id, state.projection == projection).with_for_update(nowait=nowait)).scalar_one_or_none()


def _milliseconds_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def definition_revision(db: Session, name: str, *, for_update: bool = False) -> int | None:
    query = select(DataProjection.revision).where(DataProjection.name == name)
    # Keep the definition stable through the commit that publishes rows or records a failure.
    return db.scalar(query.with_for_update() if for_update else query)


def requested_revision(db: Session, projection: str, instance_id: uuid.UUID) -> int | None:
    state = DataProjectionState
    return db.scalar(select(state.requested_revision).where(state.workflow_instance_id == instance_id, state.projection == projection))


def publish(db: Session, projection: ProjectionDescriptor, state: WorkflowInstanceState, derived: dict[type, dict[str, dict]], started: float) -> str:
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
    if revision != state.revision or definition_revision(db, projection.name, for_update=True) != projection.revision:
        db.rollback()
        return OUTDATED

    for model, rows in derived.items():
        table = model.__table__
        writable = [column for column in table.columns if column.computed is None]
        of_instance = table.c.workflow_instance_id == state.id
        published = {row["row_key"]: row for row in db.execute(select(table).where(of_instance)).mappings()}
        for row_key in published.keys() - rows.keys():
            db.execute(delete(table).where(of_instance, table.c.row_key == row_key))
        for row_key, values in rows.items():
            current = published.get(row_key)
            if current is None:
                db.execute(table.insert().values(values))
            elif any(column.key not in values for column in writable):
                # A replacement gets the same defaults as a fresh row, even after an explicit value.
                proposed = insert(table).values(values)
                # MySQL's inserted-row alias only includes columns supplied by us or by SQLAlchemy.
                replacements = {col.key: proposed.inserted[col.key] if col.key in values or col.default is not None else literal_column("DEFAULT") for col in writable}
                db.execute(proposed.on_duplicate_key_update(replacements))
            elif any(current[name] != value for name, value in values.items()):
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


def record_failure(
    db: Session, projection: ProjectionDescriptor, instance_id: uuid.UUID, revision: int, error: Exception, started: float, summary: str, retry_delay: Callable[[int], datetime.timedelta | None]
) -> str:
    """Counts the failed attempt and sets the time of the next one, or gives up.

    What was published before stays as it is.
    """
    now = _now()
    asked = _claim(db, projection.name, instance_id, nowait=False)
    if asked is None:
        db.rollback()
        return GONE
    db.add(
        DataProjectionRun(
            projection=projection.name,
            workflow_instance_id=instance_id,
            outcome=FAILED,
            workflow_revision=revision,
            projection_revision=projection.revision,
            finished_at=now,
            duration_ms=_milliseconds_since(started),
            detail="".join(traceback.format_exception(error))[-DETAIL_LENGTH :],
        )
    )
    # A superseded attempt remains in history under its own revisions.
    if asked.status != PENDING or asked.requested_revision != revision or definition_revision(db, projection.name, for_update=True) != projection.revision:
        db.commit()
        return OUTDATED
    asked.attempts += 1
    asked.last_attempt_at = now
    asked.error = summary
    delay = retry_delay(asked.attempts)
    if delay is None:
        asked.status, asked.next_attempt_at = FAILED, None
    else:
        asked.next_attempt_at = now + delay
    db.commit()
    return FAILED


def due(db: Session, projection: str, limit: int, left_out: set[uuid.UUID]) -> list[uuid.UUID]:
    """The instances whose update of the projection is due, those waiting longest first."""
    state = DataProjectionState
    due = (
        select(state.workflow_instance_id).where(state.projection == projection, state.status == PENDING, state.next_attempt_at <= _now()).order_by(state.next_attempt_at).limit(limit + len(left_out))
    )
    return [instance_id for instance_id in db.scalars(due) if instance_id not in left_out][:limit]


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


def overview(db: Session, projections: Sequence[ProjectionDescriptor]) -> list[ProjectionStatus]:
    """Every registered projection with what is waiting, what failed and how far its rebuild is."""
    state = DataProjectionState
    statuses = []
    for projection in sorted(projections, key=lambda registered: registered.name):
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
