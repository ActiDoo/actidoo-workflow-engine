# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Demo data source: the expense claims and what became of them.

One record per workflow instance that enters or changes an expense
(``TestFlowDemoExpenseCreate`` / ``TestFlowDemoExpenseChange``), with the
``DemoExpense`` version that instance wrote and how long the claim took, which
the demo projection derives. It shows what a source decides: which declared
resources it combines, which parameters it takes, what each user gets to see,
whether the forms behind a record can be read and which follow-up workflows a
record offers.
"""

import datetime
from pathlib import Path

from sqlalchemy import Row, Select, column, select
from sqlalchemy.orm import Session

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.registry_data_source import ActionDef, FieldDef, Resources, register_data_source, requires_role
from actidoo_wfe.wf.types import UserRepresentation


def _expense_claims(src: Resources, user: UserRepresentation, *, status: str | None = None, since: datetime.datetime | None = None, current_only: bool = False) -> Select:
    instances, expenses, facts = src.workflow_instances, src.model("DemoExpense"), src.projection("demo_expense_facts")
    query = (
        select(
            instances.c.id,
            expenses.c.title,
            expenses.c.amount,
            expenses.c.category,
            instances.c.title.label("process"),
            instances.c.status,
            instances.c.created_at,
            instances.c.created_by_name,
            facts.c.runtime_hours,
            # Not shown, but needed to change the expense that a claim recorded.
            expenses.c.id.label("expense_id"),
            expenses.c.description,
            expenses.c.is_current,
        )
        .join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id, isouter=True)
        # The projection follows a claim a little later, and a change has no row in it.
        .join(facts, facts.c.workflow_instance_id == instances.c.id, isouter=True)
    )
    # Editors follow every claim. Everyone else sees what has been recorded.
    if "demo-editor" not in user.roles:
        query = query.where(instances.c.status == "completed")
    if status is not None:
        query = query.where(instances.c.status == status)
    if since is not None:
        query = query.where(instances.c.created_at >= since)
    if current_only:
        # A change records the expense anew. This leaves out the versions it replaced.
        query = query.where(expenses.c.is_current.is_(True))
    return query


def _changeable(query: Select, db: Session, user: UserRepresentation) -> Select:
    """Editors may change an expense, and only its current version."""
    return requires_role("demo-editor")(query, db, user).where(column("is_current").is_(True))


def _change_payload(record: Row) -> dict:
    return {
        "source_id": str(record.expense_id),
        "title": record.title,
        "amount": float(record.amount) if record.amount is not None else None,
        "description": record.description or "",
    }


def register_demo_expense_claims() -> None:
    register_catalog("demo_data", Path(__file__).parent / "i18n")
    register_data_source(
        name="demo_expense_claims",
        label="Expense claims",
        catalog="demo_data",
        workflows=["TestFlowDemoExpenseCreate", "TestFlowDemoExpenseChange"],
        data_models=["DemoExpense"],
        projections=["demo_expense_facts"],
        key="id",
        instance_key="id",
        # Who gets a claim may also read the form it was entered with, and its receipt.
        task_data=True,
        fields=[
            FieldDef("title", label="Title"),
            FieldDef("amount", label="Amount", format="currency:EUR"),
            FieldDef("category", label="Category"),
            FieldDef("process", label="Process"),
            # The view delivers a code; the table and the charts show its label.
            FieldDef("status", label="Status", values={"running": "Running", "completed": "Completed", "cancelled": "Cancelled"}),
            FieldDef("created_at", label="Started"),
            FieldDef("created_by_name", label="Started by"),
            FieldDef("runtime_hours", label="Runtime (hours)"),
        ],
        actions=[ActionDef(key="change", label="Change", target="TestFlowDemoExpenseChange", row_filter=_changeable, payload=_change_payload)],
    )(_expense_claims)


# The scan imports this module in production too; the demo must not appear there.
if settings.show_test_workflows:
    register_demo_expense_claims()
