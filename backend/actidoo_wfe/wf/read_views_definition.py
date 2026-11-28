# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The queries behind the workflow views, and their creation.

The views stay row-level (joins and CASE only, no subquery in the select list
and no aggregate), so MySQL merges them into the query that reads them instead
of materializing every row first.
"""

from sqlalchemy import Engine, Select, Table, case, or_, select, text
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import aliased

from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask, WorkflowUser
from actidoo_wfe.wf.read_views import workflow_view_instances, workflow_view_user_tasks


def _instances() -> Select:
    created_by = aliased(WorkflowUser)
    return (
        select(
            WorkflowInstance.id.label("id"),
            WorkflowInstance.name.label("workflow_name"),
            WorkflowInstance.title.label("title"),
            WorkflowInstance.subtitle.label("subtitle"),
            case(
                (WorkflowInstance.cancelled_by_id.is_not(None), "cancelled"),
                (WorkflowInstance.is_completed, "completed"),
                else_="running",
            ).label("status"),
            WorkflowInstance.has_task_in_error_state.label("has_error"),
            WorkflowInstance.created_at.label("created_at"),
            WorkflowInstance.completed_at.label("ended_at"),
            WorkflowInstance.created_by_id.label("created_by_id"),
            created_by.full_name.label("created_by_name"),
            WorkflowInstance.cancelled_by_id.label("cancelled_by_id"),
            WorkflowInstance.cancel_reason.label("cancel_reason"),
            WorkflowInstance.revision.label("revision"),
        )
        .select_from(WorkflowInstance)
        .outerjoin(created_by, created_by.id == WorkflowInstance.created_by_id)
    )


def _user_tasks() -> Select:
    assigned_user = aliased(WorkflowUser)
    completed_by = aliased(WorkflowUser)
    return (
        select(
            WorkflowInstanceTask.id.label("id"),
            WorkflowInstanceTask.workflow_instance_id.label("workflow_instance_id"),
            WorkflowInstance.name.label("workflow_name"),
            WorkflowInstanceTask.name.label("task_name"),
            WorkflowInstanceTask.title.label("title"),
            WorkflowInstanceTask.lane.label("lane"),
            WorkflowInstanceTask.sort.label("position"),
            case(
                (WorkflowInstanceTask.state_ready, "ready"),
                (WorkflowInstanceTask.state_completed, "completed"),
                (WorkflowInstanceTask.state_error, "error"),
                else_="cancelled",
            ).label("status"),
            WorkflowInstanceTask.ready_at.label("ready_at"),
            WorkflowInstanceTask.completed_at.label("completed_at"),
            WorkflowInstanceTask.assigned_user_id.label("assigned_user_id"),
            assigned_user.full_name.label("assigned_user_name"),
            WorkflowInstanceTask.assigned_delegate_user_id.label("assigned_delegate_user_id"),
            WorkflowInstanceTask.completed_by_user_id.label("completed_by_user_id"),
            completed_by.full_name.label("completed_by_user_name"),
            WorkflowInstanceTask.completed_by_delegate_user_id.label("completed_by_delegate_user_id"),
        )
        .select_from(WorkflowInstanceTask)
        .join(WorkflowInstance, WorkflowInstance.id == WorkflowInstanceTask.workflow_instance_id)
        .outerjoin(assigned_user, assigned_user.id == WorkflowInstanceTask.assigned_user_id)
        .outerjoin(completed_by, completed_by.id == WorkflowInstanceTask.completed_by_user_id)
        .where(
            WorkflowInstanceTask.manual,
            # A task that was only predicted is in none of these states and never became ready.
            or_(
                WorkflowInstanceTask.state_ready,
                WorkflowInstanceTask.state_completed,
                WorkflowInstanceTask.state_error,
                WorkflowInstanceTask.ready_at.is_not(None),
            ),
        )
    )


def create_workflow_views(engine: Engine) -> None:
    """Create the workflow views, or replace them with the current definition."""
    with engine.begin() as connection:
        for view, query in ((workflow_view_instances, _instances()), (workflow_view_user_tasks, _user_tasks())):
            _assert_columns_match(view, query)
            sql = query.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True})
            connection.execute(text(f"CREATE OR REPLACE SQL SECURITY INVOKER VIEW `{view.name}` AS {sql}"))


def _assert_columns_match(view: Table, query: Select) -> None:
    declared = [column.name for column in view.columns]
    selected = [column.name for column in query.selected_columns]
    assert declared == selected, f"View {view.name}: declared columns {declared} differ from the query's {selected}"
