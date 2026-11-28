# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The stored state of workflow instances, read without running the workflow."""

import datetime
import uuid
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased

from actidoo_wfe.database import is_lock_unavailable
from actidoo_wfe.wf.exceptions import WorkflowInstanceBusyException
from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask, WorkflowUser
from actidoo_wfe.wf.read_views import workflow_view_instances


@dataclass(frozen=True)
class WorkflowTaskState:
    """A task that a workflow instance reached, as it is stored."""

    id: uuid.UUID
    task_name: str
    title: str | None
    lane: str | None
    position: int
    # ready, completed, error or cancelled
    status: str
    # False for a technical step such as a service task.
    is_user_task: bool
    ready_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    assigned_user_id: uuid.UUID | None
    assigned_user_name: str | None
    assigned_delegate_user_id: uuid.UUID | None
    completed_by_user_id: uuid.UUID | None
    completed_by_user_name: str | None
    completed_by_delegate_user_id: uuid.UUID | None
    # The data of the task as it was stored last.
    data: dict


@dataclass(frozen=True)
class WorkflowInstanceState:
    """The stored state of a workflow instance: what the workflow views show of it,
    its data and the tasks it reached, in the order of the workflow."""

    id: uuid.UUID
    workflow_name: str
    title: str | None
    subtitle: str | None
    # running, completed or cancelled
    status: str
    has_error: bool
    created_at: datetime.datetime
    ended_at: datetime.datetime | None
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    cancelled_by_id: uuid.UUID | None
    cancel_reason: str | None
    # Counts up every time the instance is stored.
    revision: int
    # The data of the workflow as it was stored last.
    data: dict
    tasks: tuple[WorkflowTaskState, ...]


def load_instance_state(db: Session, instance_id: uuid.UUID) -> WorkflowInstanceState | None:
    """The state of the instance as the workflow views show it, with its data and the tasks it reached.

    ``None`` if there is no such instance. The instance is read before its tasks.
    Under a store that commits in between, the tasks can only be newer than the
    revision read here, never older.
    """
    view = workflow_view_instances
    instance = db.execute(select(view, WorkflowInstance.data.label("stored")).join(WorkflowInstance, WorkflowInstance.id == view.c.id).where(view.c.id == instance_id)).mappings().first()
    if instance is None:
        return None

    task, assigned_user, completed_by = WorkflowInstanceTask, aliased(WorkflowUser), aliased(WorkflowUser)
    reached = (
        select(task, assigned_user.full_name, completed_by.full_name)
        .outerjoin(assigned_user, assigned_user.id == task.assigned_user_id)
        .outerjoin(completed_by, completed_by.id == task.completed_by_user_id)
        .where(
            task.workflow_instance_id == instance_id,
            # A task that was only predicted is in none of these states and never became ready.
            or_(task.state_ready, task.state_completed, task.state_error, task.ready_at.is_not(None)),
        )
        .order_by(task.sort)
    )
    tasks = tuple(
        WorkflowTaskState(
            id=row.id,
            task_name=row.name,
            title=row.title,
            lane=row.lane,
            position=row.sort,
            status="ready" if row.state_ready else "completed" if row.state_completed else "error" if row.state_error else "cancelled",
            is_user_task=row.manual,
            ready_at=row.ready_at,
            completed_at=row.completed_at,
            assigned_user_id=row.assigned_user_id,
            assigned_user_name=assigned_user_name,
            assigned_delegate_user_id=row.assigned_delegate_user_id,
            completed_by_user_id=row.completed_by_user_id,
            completed_by_user_name=completed_by_user_name,
            completed_by_delegate_user_id=row.completed_by_delegate_user_id,
            data=row.data or {},
        )
        for row, assigned_user_name, completed_by_user_name in db.execute(reached)
    )
    described = {column.name: instance[column.name] for column in view.c}
    # The workflow is stored as Spiff serialized it; its data sits under "data".
    return WorkflowInstanceState(**described, data=(instance["stored"] or {}).get("data") or {}, tasks=tasks)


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
