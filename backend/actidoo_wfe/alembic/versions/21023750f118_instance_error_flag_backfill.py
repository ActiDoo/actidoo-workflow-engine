# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""instance error flag backfill

Revision ID: 21023750f118
Revises: d2b6f8a4c1e7
Create Date: 2026-12-11 12:00:00.000000

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "21023750f118"
down_revision = "d2b6f8a4c1e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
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


def downgrade() -> None:
    # Nothing to undo: the values go with the column in the revision before.
    pass
