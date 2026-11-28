# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Demo projection: how long an expense claim took.

Neither the workflow views nor the ``DemoExpense`` records hold that number. The
projection derives it from the stored state of each ``TestFlowDemoExpenseCreate``
instance, and the engine keeps the table up to date in the background. The demo
data source reads it next to the claims.
"""

from decimal import Decimal

from sqlalchemy import Numeric
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.stored_state import WorkflowInstanceState

DemoFacts = extension_model_base("demo")

# A claim with this title makes the projection fail, to try Admin → Projections.
FAILING_TITLE = "Projection failure"


class DemoExpenseFact(DemoFacts, ProjectionMixin):
    _ext_table = "expense_fact"  # -> ext_demo_expense_fact

    # From the start of the claim to its end, in hours. Empty while the claim runs.
    runtime_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)


def _expense_facts(state: WorkflowInstanceState) -> list[DemoExpenseFact]:
    entered = next((task.data for task in state.tasks if task.is_user_task and task.status == "completed"), {})
    if entered.get("title") == FAILING_TITLE:
        raise RuntimeError("Intentional failure of the demo projection")
    runtime = (state.ended_at - state.created_at).total_seconds() / 3600 if state.ended_at else None
    return [DemoExpenseFact(row_key="claim", runtime_hours=None if runtime is None else round(Decimal(runtime), 2))]


def register_demo_expense_facts() -> None:
    register_projection(name="demo_expense_facts", workflow="TestFlowDemoExpenseCreate", revision=1, tables=[DemoExpenseFact])(_expense_facts)


# The scan imports this module in production too; the demo must not appear there.
if settings.show_test_workflows:
    register_demo_expense_facts()
