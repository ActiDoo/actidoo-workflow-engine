# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Travel expense claims and the individual expenses in each claim version."""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

from sqlalchemy import ForeignKeyConstraint, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import WorkflowManagedMixin, extension_model_base
from actidoo_wfe.wf.registry_data_model import register_data_model

if settings.show_test_workflows:
    DemoBase = extension_model_base("demo")

    @register_data_model(name="DemoTravelExpenseClaim")
    class DemoTravelExpenseClaim(DemoBase, WorkflowManagedMixin):
        """One employee's claim for a trip. A correction creates a new version."""

        _ext_table = "travel_expense_claim"
        __table_args__ = (UniqueConstraint("workflow_instance_id", name="uq_demo_expense_submission"),)

        employee_id: Mapped[uuid.UUID]
        employee_name: Mapped[str | None] = mapped_column(String(511))
        trip_start: Mapped[datetime.date]
        trip_end: Mapped[datetime.date]
        change_reason: Mapped[str | None] = mapped_column(Text)
        status: Mapped[str] = mapped_column(String(50))
        description: Mapped[str | None] = mapped_column(Text)

    @register_data_model(name="DemoTravelExpenseClaimItem")
    class DemoTravelExpenseClaimItem(DemoBase, WorkflowManagedMixin):
        """One expense and its optional receipt, tied to a single claim version."""

        _ext_table = "travel_expense_claim_item"
        __table_args__ = (
            ForeignKeyConstraint(["claim_id", "claim_version"], [DemoTravelExpenseClaim.id, DemoTravelExpenseClaim.version], name="fk_demo_item_claim"),
            UniqueConstraint("claim_id", "claim_version", "position", name="uq_demo_item_position"),
        )
        claim_id: Mapped[uuid.UUID]
        claim_version: Mapped[int]
        position: Mapped[int]
        expense_date: Mapped[datetime.date]
        category: Mapped[str] = mapped_column(String(100))
        amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
