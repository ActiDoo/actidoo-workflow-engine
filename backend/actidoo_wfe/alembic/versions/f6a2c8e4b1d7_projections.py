# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""projections

Revision ID: f6a2c8e4b1d7
Revises: e4c7a9b1d3f5
Create Date: 2026-11-13 23:30:00.000000

"""

from alembic import op
import sqlalchemy as sa
import actidoo_wfe.database

# revision identifiers, used by Alembic.
revision = "f6a2c8e4b1d7"
down_revision = "e4c7a9b1d3f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_projections",
        sa.Column("name", sa.String(length=190), nullable=False),
        sa.Column("workflow_name", sa.String(length=255), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("rebuild_started_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.Column("rebuild_finished_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.Column("rebuild_position", sa.Uuid(), nullable=True),
        sa.Column("last_success_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_data_projections")),
    )
    op.create_table(
        "data_projection_states",
        sa.Column("workflow_instance_id", sa.Uuid(), nullable=False),
        sa.Column("projection", sa.String(length=190), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("requested_revision", sa.Integer(), nullable=False),
        sa.Column("pending_since", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.Column("next_attempt_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("processed_revision", sa.Integer(), nullable=True),
        sa.Column("processed_projection_revision", sa.Integer(), nullable=True),
        sa.Column("processed_at", actidoo_wfe.database.UTCDateTime(), nullable=True),
        sa.ForeignKeyConstraint(["workflow_instance_id"], ["workflow_instances.id"], name="fk_dps_instance", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workflow_instance_id", "projection", name=op.f("pk_data_projection_states")),
    )
    op.create_index("ix_dps_due", "data_projection_states", ["projection", "status", "next_attempt_at"], unique=False)
    op.create_table(
        "data_projection_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("projection", sa.String(length=190), nullable=False),
        sa.Column("workflow_instance_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("workflow_revision", sa.Integer(), nullable=False),
        sa.Column("projection_revision", sa.Integer(), nullable=False),
        sa.Column("finished_at", actidoo_wfe.database.UTCDateTime(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_projection_runs")),
    )
    op.create_index("ix_dpr_projection", "data_projection_runs", ["projection", "id"], unique=False)


def downgrade() -> None:
    op.drop_table("data_projection_runs")
    op.drop_table("data_projection_states")
    op.drop_table("data_projections")
