# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Expense records, projection, data sources and pages for the demo workflows.

An employee (``demo-viewer``) files travel expense reports, and reads and corrects
their own. The department (``demo-editor``) reads and corrects those of everyone.
"""

import datetime
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Numeric, Row, Select, Text, and_, case, column, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from actidoo_wfe.i18n import register_catalog, translate_label
from actidoo_wfe.settings import settings
from actidoo_wfe.wf import repository
from actidoo_wfe.wf.extensions import (
    ActionDef,
    FieldDef,
    Page,
    Resources,
    UserRepresentation,
    WorkflowInstanceState,
    page_entry,
    register_area,
    register_data_source,
    register_page,
    register_projection,
)
from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.validation_task_helper import ValidationTaskHelper

DemoFacts = extension_model_base("demo")

# A claim with this title makes the projection fail, to try Admin → Projections.
FAILING_TITLE = "Projection failure"

EXPENSE_CATEGORIES = {"Food": "Meals", "Rail": "Rail", "Taxi": "Taxi", "Travel": "Transport", "Hotel": "Lodging", "Office": "Office supplies", "Other": "Other"}


def expense_category(data: dict) -> str | None:
    category = data.get("category")
    if category == "Other":
        return (data.get("other_category") or "").strip() or "Other"
    return category


def validate_receipt_total(vth: ValidationTaskHelper) -> None:
    amounts = [vth.value]
    items = vth.form_data.get("line_items", [])
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            return  # The form schema reports the incomplete row.
        amounts.append(item.get("line_amount"))
    if not all(isinstance(value, (int, float, Decimal)) and not isinstance(value, bool) for value in amounts):
        return
    decimals = [Decimal(str(value)) for value in amounts]
    if any(not value.is_finite() or not 0 < value <= Decimal("99999999.99") for value in decimals):
        return  # Each amount field enforces its range.
    if any(value != value.quantize(Decimal("0.01")) for value in decimals):
        vth.raise_error(translate_label("Use at most two decimal places for amounts.", "demo_data", vth.locale))
    total, *lines = decimals
    if lines and sum(lines) != total:
        vth.raise_error(translate_label("The items must add up to the receipt total.", "demo_data", vth.locale))


def validate_trip(vth: ValidationTaskHelper) -> None:
    data = vth.form_data
    if data.get("trip_start") and vth.value and vth.value < data["trip_start"]:
        vth.raise_error(translate_label("Return must be on or after departure.", "demo_data", vth.locale))
    items = data.get("line_items")
    if not items:
        vth.raise_error(translate_label("Enter at least one expense.", "demo_data", vth.locale))
    total = Decimal(0)
    for item in items:
        value = item.get("line_amount") if isinstance(item, dict) else None
        if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
            return
        amount = Decimal(str(value))
        if not amount.is_finite() or not 0 < amount <= Decimal("99999999.99"):
            return  # The amount field reports its own range error.
        if amount != amount.quantize(Decimal("0.01")):
            vth.raise_error(translate_label("Use at most two decimal places for amounts.", "demo_data", vth.locale))
        total += amount
    if total > Decimal("99999999.99"):
        vth.raise_error(translate_label("The trip total exceeds the limit.", "demo_data", vth.locale))


def persist_trip(sth: ServiceTaskHelper, *, correction: bool) -> None:
    """Write the header, dates, positions and file links together for this submission."""

    data = sth.task_data
    expense = sth.get_model("DemoExpense")
    trip = bool(data.get("trip_start"))
    items = data.get("line_items") or []
    amount = sum(Decimal(str(item["line_amount"])) for item in items) if trip else data.get("amount")
    report = expense(
        **({"id": data["source_id"]} if correction else {}),
        workflow_instance_id=sth.workflow_instance_id,
        action="UPDATE" if correction else "CREATE",
        title=data["title"],
        description=data.get("description"),
        amount=amount,
        category=None if trip else expense_category(data),
        status="submitted" if trip else "open",
    )
    sth.db.add(report)
    if trip:
        period = sth.get_model("DemoTripPeriod")
        line = sth.get_model("DemoTripItem")
        sth.db.add(
            period(
                id=sth.workflow_instance_id,
                trip_start=datetime.date.fromisoformat(data["trip_start"]),
                trip_end=datetime.date.fromisoformat(data["trip_end"]),
            )
        )
        sth.clear_files(report, "receipt")
        uploads = {
            str(link.workflow_attachment_id): link
            for link in repository.find_task_attachments_by_worfklow_instance_id(sth.db, sth.workflow_instance_id)
        }
        for position, item in enumerate(items, start=1):
            row = line(
                workflow_instance_id=sth.workflow_instance_id,
                position=position,
                title=item["item_description"],
                expense_date=datetime.date.fromisoformat(item["expense_date"]),
                category=item["category"],
                amount=item["line_amount"],
            )
            sth.db.add(row)
            receipt = item.get("receipt")
            if receipt:
                link = uploads.get(str(receipt.get("id")))
                if not link or link.attachment.hash != receipt.get("hash"):
                    raise ValueError("Receipt does not belong to this submission")
                sth.attach_files(
                    row, "receipt", {**receipt, "filename": link.filename, "mimetype": link.attachment.mimetype}
                )
    elif data.get("receipt"):
        sth.attach_files(report, "receipt", data["receipt"])
    sth.db.flush()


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


class DemoExpenseCorrection(DemoFacts, ProjectionMixin):
    _ext_table = "expense_correction"
    reason: Mapped[str | None] = mapped_column(Text)


def _correction_reason(state: WorkflowInstanceState) -> list[DemoExpenseCorrection]:
    for task in state.tasks:
        if task.is_user_task and task.status == "completed":
            return [DemoExpenseCorrection(row_key="correction", reason=task.data.get("change_reason"))]
    return []


def register_demo_expense_facts() -> None:
    register_projection(name="demo_expense_facts", workflow="TestFlowDemoExpenseCreate", revision=1, tables=[DemoExpenseFact])(_expense_facts)
    register_projection(name="demo_expense_corrections", workflow="TestFlowDemoExpenseChange", revision=1, tables=[DemoExpenseCorrection])(_correction_reason)


def _readable(src: Resources, user: UserRepresentation, query: Select, own_only: bool = False) -> Select:
    """Narrow a query over ``DemoExpense`` to the reports the user may read, and add whose each is as ``filed_by``.

    A report is that of the user who started the instance that wrote its first
    version. A correction is a later version and leaves that as it is. An
    employee reads their own reports. The department reads all of them, also one
    whose first version is missing, and with ``own_only`` only its own.
    """
    expense = src.model("DemoExpense")
    first, filed = expense.alias("first"), src.workflow_instances.alias("filed")
    query = (
        query.add_columns(filed.c.created_by_name.label("filed_by"))
        .outerjoin(first, and_(first.c.id == expense.c.id, first.c.version == 1))
        .outerjoin(filed, filed.c.id == first.c.workflow_instance_id)
    )
    if own_only or "demo-editor" not in user.roles:
        query = query.where(filed.c.created_by_id == user.id)
    return query


def _expense_records_source(src: Resources, user: UserRepresentation, *, own_only: bool = False) -> Select:
    expense = src.model("DemoExpense")
    period = src.model("DemoTripPeriod")
    query = select(
        expense.c.id, expense.c.title, period.c.trip_start, period.c.trip_end, expense.c.amount, expense.c.category,
        # An older single-expense claim was stored as "open". It is filed like the others, so the list shows one status.
        case((expense.c.status == "open", "submitted"), else_=expense.c.status).label("status"), expense.c.version,
        (expense.c.version - 1).label("changes"), expense.c.description, expense.c.created_at,
    ).select_from(expense.outerjoin(period, period.c.id == expense.c.workflow_instance_id)).where(expense.c.is_current)
    return _readable(src, user, query, own_only)


def _editable(query: Select, db: Session, user: UserRepresentation) -> Select:
    """Who reads a filed report can correct it, including older single-expense claims."""
    return query.where(column("status") == "submitted")


def _edit_payload(record: Row) -> dict:
    return {
        "source_id": str(record.id),
        "title": record.title,
        "description": record.description or "",
    }


def register_demo_expenses() -> None:
    register_catalog("demo_data", Path(__file__).parent / "i18n")
    register_data_source(
        name="demo_expenses",
        label="Travel expense reports",
        catalog="demo_data",
        model="DemoExpense",
        # The first version of a report comes from the instance that filed it.
        workflows=["TestFlowDemoExpenseCreate"],
        data_models=["DemoTripPeriod"],
        fields=[
            FieldDef("title", label="Trip purpose"),
            FieldDef("filed_by", label="Employee"),
            FieldDef("amount", label="Trip total", type="decimal", format="currency:EUR"),
            FieldDef("trip_start", label="Departure date"),
            FieldDef("trip_end", label="Return date"),
            FieldDef("status", label="Status", values={"submitted": "Filed"}),
            FieldDef("version", label="Version"),
            FieldDef("changes", label="Changes"),
            FieldDef("description", label="Description"),
            FieldDef("created_at", label="Last submitted"),
            FieldDef("receipt", label="Receipt", type="file"),
        ],
        actions=[ActionDef(key="edit", label="Correct travel expense report", target="TestFlowDemoExpenseChange", row_filter=_editable, payload=_edit_payload)],
    )(_expense_records_source)


def _trip_items_source(src: Resources, user: UserRepresentation, *, expense_id: uuid.UUID | None = None) -> Select:
    expense, line = src.model("DemoExpense"), src.model("DemoTripItem")
    query = select(line).join(expense, expense.c.workflow_instance_id == line.c.workflow_instance_id).where(
        expense.c.is_current, expense.c.id == expense_id,
    )
    return _readable(src, user, query)


def _category_totals_source(
    src: Resources, user: UserRepresentation, *, since: datetime.datetime | None = None, own_only: bool = False
) -> Select:
    expense, line = src.model("DemoExpense"), src.model("DemoTripItem")
    # Original single-expense submissions have a category and amount on the report itself.
    query = (
        select(
            func.coalesce(line.c.id, expense.c.id).label("id"),
            func.coalesce(line.c.category, expense.c.category).label("category"),
            func.coalesce(line.c.amount, expense.c.amount).label("amount"),
        )
        .select_from(expense.outerjoin(line, line.c.workflow_instance_id == expense.c.workflow_instance_id))
        .where(expense.c.is_current)
    )
    if since is not None:
        query = query.where(expense.c.created_at >= since)
    return _readable(src, user, query, own_only)


def _expense_claims_source(
    src: Resources,
    user: UserRepresentation,
    *,
    status: str | None = None,
    since: datetime.datetime | None = None,
    current_only: bool = False,
    kind: str | None = None,
    expense_id: uuid.UUID | None = None,
    own_only: bool = False,
) -> Select:
    instances, expenses, facts = src.workflow_instances, src.model("DemoExpense"), src.projection("demo_expense_facts")
    corrections = src.projection("demo_expense_corrections")
    query = (
        select(
            instances.c.id,
            expenses.c.title,
            expenses.c.amount,
            expenses.c.category,
            expenses.c.action.label("kind"),
            expenses.c.version,
            instances.c.title.label("process"),
            instances.c.status,
            instances.c.created_at,
            expenses.c.created_at.label("submitted_at"),
            instances.c.created_by_name,
            facts.c.runtime_hours,
            corrections.c.reason,
        )
        # Submitting the form writes the expense version belonging to this instance.
        .join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id)
        # The projection follows a claim a little later, and a change has no row in it.
        .join(facts, facts.c.workflow_instance_id == instances.c.id, isouter=True)
        .outerjoin(corrections, corrections.c.workflow_instance_id == instances.c.id)
    )
    if status is not None:
        query = query.where(instances.c.status == status)
    if since is not None:
        query = query.where(expenses.c.created_at >= since)
    if kind is not None:
        query = query.where(expenses.c.action == kind)
    if expense_id is not None:
        query = query.where(expenses.c.id == expense_id)
    if current_only:
        # A change records the expense anew. This leaves out the versions it replaced.
        query = query.where(expenses.c.is_current.is_(True))
    return _readable(src, user, query, own_only)


def register_demo_claims_source() -> None:
    register_catalog("demo_data", Path(__file__).parent / "i18n")
    register_data_source(
        name="demo_trip_items",
        label="Expenses",
        catalog="demo_data",
        model="DemoTripItem",
        workflows=["TestFlowDemoExpenseCreate"],
        data_models=["DemoExpense"],
        fields=[
            FieldDef("position", label="Position"),
            FieldDef("expense_date", label="Expense date"),
            FieldDef("category", label="Category", values=EXPENSE_CATEGORIES),
            FieldDef("title", label="Description"),
            FieldDef("amount", label="Amount", format="currency:EUR"),
            FieldDef("receipt", label="Receipt", type="file"),
        ],
    )(_trip_items_source)
    register_data_source(
        name="demo_trip_categories",
        label="Amount per category",
        catalog="demo_data",
        key="id",
        workflows=["TestFlowDemoExpenseCreate", "TestFlowDemoExpenseChange"],
        data_models=["DemoExpense", "DemoTripItem"],
        fields=[
            FieldDef("category", label="Category", values=EXPENSE_CATEGORIES),
            FieldDef("amount", label="Amount", format="currency:EUR"),
        ],
    )(_category_totals_source)
    register_data_source(
        name="demo_expense_claims",
        label="Expense claims",
        catalog="demo_data",
        workflows=["TestFlowDemoExpenseCreate", "TestFlowDemoExpenseChange"],
        data_models=["DemoExpense"],
        projections=["demo_expense_facts", "demo_expense_corrections"],
        key="id",
        instance_key="id",
        # Who gets a claim may also read the form it was entered with, and its receipt.
        task_data=True,
        fields=[
            FieldDef("title", label="Title"),
            FieldDef("amount", label="Amount", format="currency:EUR"),
            FieldDef("category", label="Category", values=EXPENSE_CATEGORIES),
            FieldDef("kind", label="Request type", values={"CREATE": "Original claim", "UPDATE": "Change request"}),
            FieldDef("version", label="Version"),
            FieldDef("reason", label="Reason for correction"),
            FieldDef("process", label="Process"),
            # The view delivers a code; the table and the charts show its label.
            FieldDef(
                "status",
                label="Status",
                values={"running": "Running", "completed": "Completed", "cancelled": "Cancelled"},
            ),
            FieldDef("created_at", label="Started"),
            FieldDef("submitted_at", label="Submitted"),
            FieldDef("created_by_name", label="Started by"),
            FieldDef("runtime_hours", label="Runtime (hours)"),
        ],
    )(_expense_claims_source)


SOURCE = "demo_expense_claims"
EXPENSES = "demo_expenses"


def _expense_records_page(page: Page) -> None:
    page.start_workflow("TestFlowDemoExpenseCreate", label="Start travel expense report")
    columns, params = ["title", "trip_start", "trip_end", "amount", "status", "changes"], {}
    # The department reads the reports of everyone: it sees whose each is and can narrow to its own.
    if "demo-editor" in page.user.roles:
        params["own_only"] = page.checkbox("mine", label="Only my reports")
        columns.insert(1, "filed_by")
    current = page.table(
        "records", source=EXPENSES, params=params, columns=columns,
        sort="created_at.desc", selectable=True, selection_view="detail", export=True, title="",
    )
    if current:
        page.current_record(current, fields=["trip_start", "trip_end", "amount", "status", "description"])
        history = {"expense_id": current.key}
        page.table("items", source="demo_trip_items", params=history, title="Expenses", search=False, sort="position.asc",
                   columns=["expense_date", "category", "title", "amount", "receipt"])
        submission = page.table(
            "history", source=SOURCE, params=history, title="Submission history",
            columns=["kind", "submitted_at", "amount", "reason"], sort="version.desc", selectable=True, search=False,
        )
        page.submitted_forms(submission, title="Submitted form")


def _expense_figures(page: Page) -> None:
    since = page.date("since", label="Submitted since")
    params = {"since": since}
    if "demo-editor" in page.user.roles:
        params["own_only"] = page.checkbox("mine", label="Only my reports")
    # A change claims an expense anew, so amounts count each expense once: as it is now.
    current = {**params, "current_only": True}
    page.key_figure(label="Original claims", source=SOURCE, params={**params, "kind": "CREATE"})
    page.key_figure(label="Change requests", source=SOURCE, params={**params, "kind": "UPDATE"})
    page.key_figure(label="Current total amount", source=SOURCE, params=current, measure="sum", field="amount")
    page.key_figure(label="Average trip total", source=SOURCE, params=current, measure="avg", field="amount")
    page.key_figure(label="Average original claim duration (hours)", source=SOURCE, params=params, measure="avg", field="runtime_hours")
    # The chart over time gets the room: two thirds of the width.
    by_category, per_month = page.columns(1, 2)
    with by_category:
        page.chart(title="Amount per category", source="demo_trip_categories", params=params, group_by="category", measure="sum", field="amount")
    with per_month:
        page.chart(title="Submissions per month", source=SOURCE, params=params, group_by="submitted_at", bucket="month", kind="line")


def register_demo_pages() -> None:
    register_catalog("demo_pages", Path(__file__).parent / "i18n")
    register_page(name="demo_expense_records", title="Travel expense reports", catalog="demo_pages", roles=["demo-viewer", "demo-editor"], sources=[EXPENSES, SOURCE, "demo_trip_items"])(_expense_records_page)
    register_page(name="demo_expense_figures", title="Expense summary", catalog="demo_pages", roles=["demo-viewer", "demo-editor"], sources=[SOURCE, "demo_trip_categories"])(_expense_figures)
    register_area(
        "demo_expenses",
        label="Travel expenses",
        catalog="demo_pages",
        entries=[page_entry("demo_expense_records", label="Expense reports"), page_entry("demo_expense_figures", label="Reports")],
    )


if settings.show_test_workflows:
    register_demo_expense_facts()
    register_demo_expenses()
    register_demo_claims_source()
    register_demo_pages()
