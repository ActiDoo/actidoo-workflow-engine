# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The workflow views: what happened in workflow instances, with stable columns.

Two database views over the workflow tables. Readers outside the workflow module
query these instead of the tables, whose layout may change with any release. A
view copies nothing; it shows the committed state of the tables.

This module only declares the columns. ``read_views_definition`` holds the
queries behind the views and creates them.
"""

import sqlalchemy as sa

from actidoo_wfe.database import UTCDateTime

# A metadata of its own: the views are no tables to create or migrate.
views_metadata = sa.MetaData()

# One row per workflow instance.
workflow_view_instances = sa.Table(
    "workflow_view_instances",
    views_metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("workflow_name", sa.String(255)),
    sa.Column("title", sa.String(255)),
    sa.Column("subtitle", sa.String(255)),
    # running, completed or cancelled
    sa.Column("status", sa.String(16)),
    # a task of the instance is in error state
    sa.Column("has_error", sa.Boolean),
    sa.Column("created_at", UTCDateTime),
    # set when the instance completed or was cancelled
    sa.Column("ended_at", UTCDateTime),
    sa.Column("created_by_id", sa.Uuid),
    sa.Column("created_by_name", sa.String(255)),
    sa.Column("cancelled_by_id", sa.Uuid),
    sa.Column("cancel_reason", sa.Text),
    # counts up with every stored change of the instance
    sa.Column("revision", sa.Integer),
)

# One row per user task that a workflow instance reached. Tasks that were only
# predicted are left out.
workflow_view_user_tasks = sa.Table(
    "workflow_view_user_tasks",
    views_metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("workflow_instance_id", sa.Uuid),
    sa.Column("workflow_name", sa.String(255)),
    sa.Column("task_name", sa.String(255)),
    sa.Column("title", sa.String(255)),
    sa.Column("lane", sa.String(255)),
    # order of the tasks within the workflow instance
    sa.Column("position", sa.Integer),
    # ready, completed, error or cancelled
    sa.Column("status", sa.String(16)),
    # empty for a task that became ready before this was recorded
    sa.Column("ready_at", UTCDateTime),
    sa.Column("completed_at", UTCDateTime),
    sa.Column("assigned_user_id", sa.Uuid),
    sa.Column("assigned_user_name", sa.String(255)),
    sa.Column("assigned_delegate_user_id", sa.Uuid),
    sa.Column("completed_by_user_id", sa.Uuid),
    sa.Column("completed_by_user_name", sa.String(255)),
    sa.Column("completed_by_delegate_user_id", sa.Uuid),
)


def participant_instance_ids(user) -> sa.Select:
    """A select of the ids of the workflow instances the user takes part in.

    The user started the instance, a task of it is assigned to the user or to
    them as a delegate, or the user holds a role of a lane that has a task of it.
    """
    from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask, WorkflowInstanceTaskRole, WorkflowRole, WorkflowUserRole

    user_role_names = sa.select(WorkflowRole.name).join(WorkflowUserRole, WorkflowRole.id == WorkflowUserRole.role_id).where(WorkflowUserRole.user_id == user.id)
    return (
        sa.select(WorkflowInstance.id)
        .distinct()
        .outerjoin(WorkflowInstanceTask, WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id)
        .outerjoin(WorkflowInstanceTaskRole, WorkflowInstanceTaskRole.workflow_instance_task_id == WorkflowInstanceTask.id)
        .where(
            sa.or_(
                WorkflowInstance.created_by_id == user.id,
                WorkflowInstanceTask.assigned_user_id == user.id,
                WorkflowInstanceTask.assigned_delegate_user_id == user.id,
                WorkflowInstanceTaskRole.name.in_(user_role_names),
            ),
        )
    )
