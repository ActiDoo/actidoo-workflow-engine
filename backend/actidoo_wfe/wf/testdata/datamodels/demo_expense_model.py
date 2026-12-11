# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Demo data model: the expenses that the demo workflows record.

``DemoExpense`` is a workflow-managed data model: rows are created and versioned
exclusively through the ``TestFlowDemoExpenseCreate`` / ``TestFlowDemoExpenseChange``
workflows. The demo data sources decide who reads them. The model is registered
only when test workflows are enabled, so it never appears in production.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from sqlalchemy import Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import DataModelMixin, WorkflowManagedMixin, extension_model_base
from actidoo_wfe.wf.registry_data_model import register_data_model

DemoBase = extension_model_base("demo")


class DemoExpense(DemoBase, WorkflowManagedMixin):
    _ext_table = "expense"  # -> __tablename__ = "ext_demo_expense"

    # ``title`` comes from WorkflowManagedMixin (reserved record title) — declaring
    # an own column here would shadow it and fail at registration. The mixin also
    # gives the mandatory ``workflow_instance_id`` provenance, set by the service tasks.
    amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ``receipt`` is a file field: its references live in the data_model_files
    # side table, not in a column. A data source names it with FieldDef(type="file").


class DemoTripPeriod(DemoBase, DataModelMixin):
    """One travel period per submission. Its id is the producing workflow instance."""
    _ext_table = "trip_period"
    trip_start: Mapped[datetime.date]
    trip_end: Mapped[datetime.date]


class DemoTripItem(DemoBase, WorkflowManagedMixin):
    """A submitted line and its receipt belong to one immutable trip submission."""
    _ext_table = "trip_item"
    position: Mapped[int]
    expense_date: Mapped[datetime.date]
    category: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))


def register_demo_expense() -> None:
    """Register the demo model. Idempotent (the registry dedups by model class)."""
    register_data_model(name="DemoExpense")(DemoExpense)
    register_data_model(name="DemoTripPeriod")(DemoTripPeriod)
    register_data_model(name="DemoTripItem")(DemoTripItem)


# Registered only with test workflows enabled — the venusian scan imports this
# module in production too, and the demo must not appear there.
if settings.show_test_workflows:
    register_demo_expense()
