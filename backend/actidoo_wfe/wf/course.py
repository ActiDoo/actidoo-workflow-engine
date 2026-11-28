# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The course of a workflow instance: the steps it went through."""

import datetime
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from actidoo_wfe.wf import service_i18n
from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask
from actidoo_wfe.wf.read_views import workflow_view_user_tasks

_OPEN = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)


@dataclass(frozen=True)
class CourseStep:
    """A step in the course of a workflow instance."""

    task_id: uuid.UUID
    title: str
    lane: str | None
    # ready, completed, error or cancelled
    status: str
    # False for a technical step; those appear only when they failed.
    is_user_task: bool
    # Empty for a task that became ready before this was recorded.
    ready_at: datetime.datetime | None = None
    completed_at: datetime.datetime | None = None
    assigned_user_name: str | None = None
    completed_by_user_name: str | None = None


def _order(began: datetime.datetime | None, ended: datetime.datetime | None, position: int) -> tuple:
    """Sorts steps by when they began, then by when they ended; open steps come last.

    A task that became ready before this was recorded counts from its end. The
    position decides among steps of the same second.
    """
    return (began or ended or _OPEN, ended or _OPEN, position)


def get_course_of_instance(db: Session, workflow_instance_id: uuid.UUID, locale: str | None) -> list[CourseStep]:
    """The steps a workflow instance went through, in the order of time.

    The user tasks the instance reached, and the technical steps that failed. A
    failed step carries its title, never the error itself.
    """
    workflow_name = db.scalar(select(WorkflowInstance.name).where(WorkflowInstance.id == workflow_instance_id))
    if workflow_name is None:
        return []

    def translated(msgid: str | None) -> str | None:
        return service_i18n.translate_string(msgid=msgid, workflow_name=workflow_name, locale=locale) if msgid else None

    user_tasks = workflow_view_user_tasks
    steps = [
        (
            _order(row["ready_at"], row["completed_at"], row["position"]),
            CourseStep(
                task_id=row["id"],
                title=translated(row["title"]) or row["task_name"],
                lane=translated(row["lane"]),
                status=row["status"],
                is_user_task=True,
                ready_at=row["ready_at"],
                completed_at=row["completed_at"],
                assigned_user_name=row["assigned_user_name"],
                completed_by_user_name=row["completed_by_user_name"],
            ),
        )
        for row in db.execute(select(user_tasks).where(user_tasks.c.workflow_instance_id == workflow_instance_id)).mappings()
    ]
    task = WorkflowInstanceTask
    failed_steps = select(task.id, task.title, task.name, task.lane, task.error_at, task.sort).where(
        task.workflow_instance_id == workflow_instance_id,
        task.manual.is_(False),
        task.state_error,
    )
    steps += [
        (
            _order(row["error_at"], row["error_at"], row["sort"]),
            CourseStep(task_id=row["id"], title=translated(row["title"]) or row["name"], lane=translated(row["lane"]), status="error", is_user_task=False),
        )
        for row in db.execute(failed_steps).mappings()
    ]
    return [step for _, step in sorted(steps, key=lambda ordered: ordered[0])]
