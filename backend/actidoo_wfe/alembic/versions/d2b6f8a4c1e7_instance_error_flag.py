# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""instance error flag

Revision ID: d2b6f8a4c1e7
Revises: c5e8a1f3d7b9
Create Date: 2026-11-13 12:30:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "d2b6f8a4c1e7"
down_revision = "c5e8a1f3d7b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workflow_instances",
        sa.Column("has_task_in_error_state", sa.Boolean(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        UPDATE workflow_instances
        SET has_task_in_error_state = 1
        WHERE EXISTS (
            SELECT 1 FROM workflow_instance_tasks
            WHERE workflow_instance_tasks.workflow_instance_id = workflow_instances.id
              AND workflow_instance_tasks.state_error = 1
        )
        """
    )
    op.create_index(
        "ix_workflow_instances_has_task_in_error_state",
        "workflow_instances",
        ["has_task_in_error_state"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_instances_has_task_in_error_state", table_name="workflow_instances")
    op.drop_column("workflow_instances", "has_task_in_error_state")
