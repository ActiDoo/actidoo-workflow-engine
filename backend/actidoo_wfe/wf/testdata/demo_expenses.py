# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Expense records, projection, data sources and pages for the demo workflows."""

import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Numeric, Row, Select, column, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_data_sources import ActionDef, FieldDef, Resources, register_data_source, requires_role
from actidoo_wfe.wf.service_pages import Page, course, page_entry, record_overview, register_area, register_page, workflow_start_entry
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.types import UserRepresentation, WorkflowInstanceState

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


def _expense_records_source(src: Resources, user: UserRepresentation) -> Select:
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
    )(_expense_records_source)


def _expense_claims_source(src: Resources, user: UserRepresentation, *, status: str | None = None, since: datetime.datetime | None = None, current_only: bool = False) -> Select:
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
        # Submitting the form writes the expense version belonging to this instance.
        .join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id)
        # The projection follows a claim a little later, and a change has no row in it.
        .join(facts, facts.c.workflow_instance_id == instances.c.id, isouter=True)
    )
    # Viewers see completed claims only.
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


def register_demo_claims_source() -> None:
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
    )(_expense_claims_source)


SOURCE = "demo_expense_claims"
EXPENSES = "demo_expenses"


def _expense_records_page(page: Page) -> None:
    # The description is long: the table leaves it out, the opened expense shows it.
    record_overview(page, source=EXPENSES, columns=["title", "amount", "category", "status", "created_at", "receipt"])


def _expense_claims_page(page: Page) -> None:
    status = page.select(
        "status",
        label="Status",
        options=[("", "All"), ("running", "Running"), ("completed", "Completed"), ("cancelled", "Cancelled")],
    )
    since = page.date("since", label="Started since")
    params = {"status": status or None, "since": since}

    if page.tabs("view", options=[("claims", "Claims"), ("figures", "Figures")]) == "claims":
        selected = page.table(
            "claims",
            source=SOURCE,
            params=params,
            columns=["title", "amount", "status", "created_at", "created_by_name"],
            selectable="detail",
            sort="created_at.desc",
        )
        if selected:
            course(page, source=SOURCE, params=params, instance=selected, title="Course")
        else:
            page.start_workflow("TestFlowDemoExpenseCreate", label="Enter an expense")
        return

    _expense_figures(page, params=params)


def _expense_figures(page: Page, *, params: dict | None = None) -> None:
    params = params or {}
    # A change claims an expense anew, so amounts count each expense once: as it is now.
    current = {**params, "current_only": True}
    page.key_figure(label="Claims", source=SOURCE, params=params)
    page.key_figure(label="Total amount", source=SOURCE, params=current, measure="sum", field="amount")
    page.key_figure(label="Average amount", source=SOURCE, params=current, measure="avg", field="amount")
    page.key_figure(label="Average runtime in hours", source=SOURCE, params=params, measure="avg", field="runtime_hours")
    # The chart over time gets the room: two thirds of the width.
    by_category, per_month = page.columns(1, 2)
    with by_category:
        page.chart(title="Amount per category", source=SOURCE, params=current, group_by="category", measure="sum", field="amount")
    with per_month:
        page.chart(title="Claims per month", source=SOURCE, params=params, group_by="created_at", bucket="month", kind="line")


def register_demo_pages() -> None:
    register_catalog("demo_pages", Path(__file__).parent / "i18n")
    register_page(
        name="demo_expense_claims",
        title="Expense claims",
        catalog="demo_pages",
        roles=["demo-viewer", "demo-editor"],
        sources=[SOURCE],
    )(_expense_claims_page)
    register_page(name="demo_expense_records", title="Demo Expenses", catalog="demo_pages", roles=["demo-viewer", "demo-editor"], sources=[EXPENSES])(_expense_records_page)
    register_page(name="demo_expense_figures", title="Expense summary", catalog="demo_pages", roles=["demo-viewer", "demo-editor"], sources=[SOURCE])(_expense_figures)
    register_area(
        "demo_expenses",
        label="Expenses",
        catalog="demo_pages",
        entries=[
            page_entry("demo_expense_claims"),
            page_entry("demo_expense_records"),
            workflow_start_entry("TestFlowDemoExpenseCreate", label="Enter an expense"),
        ],
    )
    register_area("demo_reports", label="Reports", catalog="demo_pages", entries=[page_entry("demo_expense_figures")])


if settings.show_test_workflows:
    register_demo_expense_facts()
    register_demo_expenses()
    register_demo_claims_source()
    register_demo_pages()
