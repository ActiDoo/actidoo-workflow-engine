# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""instance revision

Revision ID: e4c7a9b1d3f5
Revises: d2b6f8a4c1e7
Create Date: 2026-11-13 13:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "e4c7a9b1d3f5"
down_revision = "d2b6f8a4c1e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workflow_instances",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("workflow_instances", "revision")
