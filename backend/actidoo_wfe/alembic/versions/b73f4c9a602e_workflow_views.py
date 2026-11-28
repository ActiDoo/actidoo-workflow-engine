# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Create the workflow instance and user task views."""

from alembic import op
from sqlalchemy import Connection, text

revision = "b73f4c9a602e"
down_revision = "f6a2c8e4b1d7"
branch_labels = None
depends_on = None


def create_workflow_views(connection: Connection) -> None:
    """Install this revision's definitions, also used when stamping a fresh database."""
    connection.execute(text("""
        CREATE OR REPLACE SQL SECURITY INVOKER VIEW workflow_view_instances AS
        SELECT i.id, i.name AS workflow_name, i.title, i.subtitle,
               CASE WHEN i.cancelled_by_id IS NOT NULL THEN 'cancelled'
                    WHEN i.is_completed THEN 'completed' ELSE 'running' END AS status,
               i.has_task_in_error_state AS has_error, i.created_at, i.completed_at AS ended_at,
               i.created_by_id, creator.full_name AS created_by_name,
               i.cancelled_by_id, i.cancel_reason, i.revision
        FROM workflow_instances AS i
        LEFT JOIN workflow_users AS creator ON creator.id = i.created_by_id
    """))
    connection.execute(text("""
        CREATE OR REPLACE SQL SECURITY INVOKER VIEW workflow_view_user_tasks AS
        SELECT t.id, t.workflow_instance_id, i.name AS workflow_name, t.name AS task_name,
               t.title, t.lane, t.sort AS position,
               CASE WHEN t.state_ready THEN 'ready' WHEN t.state_completed THEN 'completed'
                    WHEN t.state_error THEN 'error' ELSE 'cancelled' END AS status,
               t.ready_at, t.completed_at, t.assigned_user_id, assignee.full_name AS assigned_user_name,
               t.assigned_delegate_user_id, t.completed_by_user_id, completer.full_name AS completed_by_user_name,
               t.completed_by_delegate_user_id
        FROM workflow_instance_tasks AS t
        JOIN workflow_instances AS i ON i.id = t.workflow_instance_id
        LEFT JOIN workflow_users AS assignee ON assignee.id = t.assigned_user_id
        LEFT JOIN workflow_users AS completer ON completer.id = t.completed_by_user_id
        WHERE t.`manual` = 1 AND (t.state_ready = 1 OR t.state_completed = 1 OR t.state_error = 1 OR t.ready_at IS NOT NULL)
    """))


def upgrade() -> None:
    create_workflow_views(op.get_bind())


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS workflow_view_user_tasks")
    op.execute("DROP VIEW IF EXISTS workflow_view_instances")
