# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Demo data source: the expenses, as records of the data model ``DemoExpense``.

One record per expense, as it is now. The source names the model whose records
it delivers, so a page can open an expense with its versions and its receipt.
An editor can change an expense that is still open.
"""

from pathlib import Path

from sqlalchemy import Row, Select, column, select
from sqlalchemy.orm import Session

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.registry_data_source import ActionDef, FieldDef, Resources, register_data_source, requires_role
from actidoo_wfe.wf.types import UserRepresentation


def _expenses(src: Resources, user: UserRepresentation) -> Select:
    expense = src.model("DemoExpense")
    # One row per record: its current version.
    return select(expense.c.id, expense.c.title, expense.c.amount, expense.c.category, expense.c.status, expense.c.description, expense.c.created_at).where(expense.c.is_current)


def _editable(query: Select, db: Session, user: UserRepresentation) -> Select:
    """Editors may change an expense while it is open."""
    return requires_role("demo-editor")(query, db, user).where(column("status") == "open")


def _edit_payload(record: Row) -> dict:
    return {
        "source_id": str(record.id),
        "title": record.title,
        "amount": float(record.amount) if record.amount is not None else None,
        # The edit form takes a text, never nothing.
        "description": record.description or "",
    }


def register_demo_expenses() -> None:
    register_catalog("demo_data", Path(__file__).parent / "i18n")
    register_data_source(
        name="demo_expenses",
        label="Demo Expenses",
        catalog="demo_data",
        model="DemoExpense",
        fields=[
            FieldDef("title", label="Title"),
            FieldDef("amount", label="Amount", type="decimal", format="currency:EUR"),
            FieldDef("category", label="Category"),
            FieldDef("status", label="Status"),
            FieldDef("description", label="Description"),
            FieldDef("created_at", label="Created"),
            FieldDef("receipt", label="Receipt", type="file"),
        ],
        actions=[ActionDef(key="edit", label="Edit", target="TestFlowDemoExpenseChange", row_filter=_editable, payload=_edit_payload)],
    )(_expenses)


# The scan imports this module in production too; the demo must not appear there.
if settings.show_test_workflows:
    register_demo_expenses()
