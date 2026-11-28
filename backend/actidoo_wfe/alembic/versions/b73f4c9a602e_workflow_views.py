# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Create the workflow instance and user task views."""

from alembic import op
from sqlalchemy import Connection, Select, case, column, or_, select, table, true
from sqlalchemy.sql import TableClause

from actidoo_wfe.database_models import CreateInvokerView, DropViewIfExists

revision = "b73f4c9a602e"
down_revision = "f6a2c8e4b1d7"
branch_labels = None
depends_on = None


def _source_table(name: str, *columns: str) -> TableClause:
    return table(name, *(column(key) for key in columns))


# Keep the source columns as they were at this revision.
instances = _source_table(
    "workflow_instances",
    "id",
    "name",
    "title",
    "subtitle",
    "cancelled_by_id",
    "is_completed",
    "has_task_in_error_state",
    "created_at",
    "completed_at",
    "created_by_id",
    "cancel_reason",
    "revision",
).alias("i")
tasks = _source_table(
    "workflow_instance_tasks",
    "id",
    "workflow_instance_id",
    "name",
    "title",
    "lane",
    "sort",
    "state_ready",
    "state_completed",
    "state_error",
    "ready_at",
    "completed_at",
    "assigned_user_id",
    "assigned_delegate_user_id",
    "completed_by_user_id",
    "completed_by_delegate_user_id",
    "manual",
).alias("t")
users = _source_table("workflow_users", "id", "full_name")


def _instance_rows() -> Select:
    creator = users.alias("creator")
    return select(
        instances.c.id,
        instances.c.name.label("workflow_name"),
        instances.c.title,
        instances.c.subtitle,
        case(
            (instances.c.cancelled_by_id.is_not(None), "cancelled"),
            (instances.c.is_completed, "completed"),
            else_="running",
        ).label("status"),
        instances.c.has_task_in_error_state.label("has_error"),
        instances.c.created_at,
        instances.c.completed_at.label("ended_at"),
        instances.c.created_by_id,
        creator.c.full_name.label("created_by_name"),
        instances.c.cancelled_by_id,
        instances.c.cancel_reason,
        instances.c.revision,
    ).select_from(instances.outerjoin(creator, creator.c.id == instances.c.created_by_id))


def _user_task_rows() -> Select:
    assignee = users.alias("assignee")
    completer = users.alias("completer")
    return (
        select(
            tasks.c.id,
            tasks.c.workflow_instance_id,
            instances.c.name.label("workflow_name"),
            tasks.c.name.label("task_name"),
            tasks.c.title,
            tasks.c.lane,
            tasks.c.sort.label("position"),
            case(
                (tasks.c.state_ready, "ready"),
                (tasks.c.state_completed, "completed"),
                (tasks.c.state_error, "error"),
                else_="cancelled",
            ).label("status"),
            tasks.c.ready_at,
            tasks.c.completed_at,
            tasks.c.assigned_user_id,
            assignee.c.full_name.label("assigned_user_name"),
            tasks.c.assigned_delegate_user_id,
            tasks.c.completed_by_user_id,
            completer.c.full_name.label("completed_by_user_name"),
            tasks.c.completed_by_delegate_user_id,
        )
        .select_from(tasks.join(instances, instances.c.id == tasks.c.workflow_instance_id))
        .outerjoin(assignee, assignee.c.id == tasks.c.assigned_user_id)
        .outerjoin(completer, completer.c.id == tasks.c.completed_by_user_id)
        .where(
            tasks.c.manual == true(),
            or_(tasks.c.state_ready == true(), tasks.c.state_completed == true(), tasks.c.state_error == true(), tasks.c.ready_at.is_not(None)),
        )
    )


def create_workflow_views(connection: Connection) -> None:
    """Install this revision's definitions, also used when stamping a fresh database."""
    connection.execute(CreateInvokerView("workflow_view_instances", _instance_rows()))
    connection.execute(CreateInvokerView("workflow_view_user_tasks", _user_task_rows()))


def upgrade() -> None:
    create_workflow_views(op.get_bind())


def downgrade() -> None:
    op.execute(DropViewIfExists("workflow_view_user_tasks"))
    op.execute(DropViewIfExists("workflow_view_instances"))
