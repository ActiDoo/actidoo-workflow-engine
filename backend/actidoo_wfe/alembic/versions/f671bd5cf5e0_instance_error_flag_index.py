# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""instance error flag index

Revision ID: f671bd5cf5e0
Revises: 21023750f118
Create Date: 2026-12-11 12:10:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "f671bd5cf5e0"
down_revision = "21023750f118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_workflow_instances_has_task_in_error_state",
        "workflow_instances",
        ["has_task_in_error_state"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_instances_has_task_in_error_state", table_name="workflow_instances")
