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

from sqlalchemy import Numeric, Row, Select, and_, column, func, select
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

CLAIM = "DemoTravelExpenseClaim"
ITEM = "DemoTravelExpenseClaimItem"
DATA_CATALOG = "demo_data"


def validate_trip(vth: ValidationTaskHelper) -> None:
    data = vth.form_data
    if data.get("trip_start") and vth.value and vth.value < data["trip_start"]:
        vth.raise_error(translate_label("Return must be on or after departure.", DATA_CATALOG, vth.locale))
    items = data.get("line_items")
    if not items:
        vth.raise_error(translate_label("Enter at least one expense.", DATA_CATALOG, vth.locale))
    total = Decimal(0)
    for item in items:
        value = item.get("line_amount") if isinstance(item, dict) else None
        if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
            return
        amount = Decimal(str(value))
        if not amount.is_finite() or not 0 < amount <= Decimal("99999999.99"):
            return  # The amount field reports its own range error.
        if amount != amount.quantize(Decimal("0.01")):
            vth.raise_error(translate_label("Use at most two decimal places for amounts.", DATA_CATALOG, vth.locale))
        total += amount
    if total > Decimal("99999999.99"):
        vth.raise_error(translate_label("The trip total exceeds the limit.", DATA_CATALOG, vth.locale))


def _correction_source(db, claim_model, data):
    # The form shows the server-owned id and version. Lock this exact version
    # until commit so two submissions cannot both replace it.
    if not data.get("source_id") or not data.get("source_version"):
        return None
    return db.scalar(
        select(claim_model)
        .where(claim_model.id == data["source_id"], claim_model.version == data["source_version"], claim_model.is_current)
        .with_for_update()
    )


def validate_correction(vth: ValidationTaskHelper) -> None:
    if _correction_source(vth.db, vth.get_model(CLAIM), vth.form_data) is None:
        vth.raise_error(translate_label("Open the latest report and start a new correction.", DATA_CATALOG, vth.locale))
    # A cleared, optional upload disappears from the submitted row. Make the
    # removal explicit so the form merge cannot restore the old receipt.
    items = vth.form_data.get("line_items")
    if not isinstance(items, list):
        return
    for item in items:
        if isinstance(item, dict) and not item.get("receipt"):
            item["receipt"] = {"id": "", "hash": "", "filename": "", "mimetype": ""}


def persist_trip(sth: ServiceTaskHelper, *, correction: bool) -> None:
    """A failed service task must leave the preceding version and all its files intact."""
    claim_model = sth.get_model(CLAIM)
    with sth.db.begin_nested():
        # A retry of the same submission must not append another version.
        if sth.db.scalar(select(claim_model.id).where(claim_model.workflow_instance_id == sth.workflow_instance_id)):
            return
        data = sth.task_data
        if correction:
            previous = _correction_source(sth.db, claim_model, data)
            if previous is None:
                raise ValueError("The claim version being corrected is no longer current")
            claim_id = previous.id
            employee_id, employee_name = previous.employee_id, previous.employee_name
        else:
            employee = sth.get_created_by()
            claim_id = None
            employee_id, employee_name = employee.id, employee.full_name

        claim = claim_model(
            id=claim_id,
            workflow_instance_id=sth.workflow_instance_id,
            action="UPDATE" if correction else "CREATE",
            employee_id=employee_id,
            employee_name=employee_name,
            change_reason=data.get("change_reason") if correction else None,
            trip_start=datetime.date.fromisoformat(data["trip_start"]),
            trip_end=datetime.date.fromisoformat(data["trip_end"]),
            title=data["title"],
            description=data.get("description"),
            status="submitted",
        )
        sth.db.add(claim)
        sth.db.flush()  # The model assigns the claim id and version.
        _store_items(sth, claim, data["line_items"])


def _store_items(sth: ServiceTaskHelper, claim, items: list[dict]) -> None:
    line = sth.get_model(ITEM)
    uploads = {
        str(link.workflow_attachment_id): link
        for link in repository.find_task_attachments_by_worfklow_instance_id(sth.db, sth.workflow_instance_id)
    }
    for position, item in enumerate(items, start=1):
        row = line(
            claim_id=claim.id,
            claim_version=claim.version,
            workflow_instance_id=sth.workflow_instance_id,
            position=position,
            title=item["item_description"],
            expense_date=datetime.date.fromisoformat(item["expense_date"]),
            category=item["category"],
            amount=Decimal(str(item["line_amount"])),
        )
        sth.db.add(row)
        receipt = item.get("receipt")
        if receipt and any(receipt.values()):
            link = uploads.get(str(receipt.get("id")))
            if not link or link.attachment.hash != receipt.get("hash"):
                raise ValueError("Receipt does not belong to this submission")
            sth.attach_files(row, "receipt", {**receipt, "filename": link.filename, "mimetype": link.attachment.mimetype})


if settings.show_test_workflows:
    PAGE_CATALOG = "demo_pages"
    ROLES = ["demo-viewer", "demo-editor"]
    CREATE_WORKFLOW = "TestFlowDemoExpenseCreate"
    CHANGE_WORKFLOW = "TestFlowDemoExpenseChange"
    PROJECTION = "demo_expense_facts"
    EXPENSES = "demo_expenses"
    SUBMISSIONS = "demo_expense_claims"
    TRIP_ITEMS = "demo_trip_items"
    TRIP_CATEGORIES = "demo_trip_categories"

    register_catalog(DATA_CATALOG, Path(__file__).parent / "i18n")
    register_catalog(PAGE_CATALOG, Path(__file__).parent / "i18n")

    # A claim with this title makes the projection fail, to try Admin → Projections.
    FAILING_TITLE = "Projection failure"

    EXPENSE_CATEGORIES = {"Food": "Meals", "Rail": "Rail", "Taxi": "Taxi", "Travel": "Transport", "Hotel": "Lodging", "Office": "Office supplies", "Other": "Other"}
    CATEGORY = FieldDef("category", label="Category", values=EXPENSE_CATEGORIES)
    AMOUNT = FieldDef("amount", label="Amount", format="currency:EUR")
    VERSION = FieldDef("version", label="Version")

    DemoFacts = extension_model_base("demo")

    class DemoExpenseFact(DemoFacts, ProjectionMixin):
        _ext_table = "expense_fact"  # -> ext_demo_expense_fact

        # From the start of the claim to its end, in hours. Empty while the claim runs.
        runtime_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    @register_projection(name=PROJECTION, workflow=CREATE_WORKFLOW, revision=1, tables=[DemoExpenseFact])
    def _expense_facts(state: WorkflowInstanceState) -> list[DemoExpenseFact]:
        entered = next((task.data for task in state.tasks if task.is_user_task and task.status == "completed"), {})
        if entered.get("title") == FAILING_TITLE:
            raise RuntimeError("Intentional failure of the demo projection")
        runtime = (state.ended_at - state.created_at).total_seconds() / 3600 if state.ended_at else None
        return [DemoExpenseFact(row_key="claim", runtime_hours=None if runtime is None else round(Decimal(runtime), 2))]

    def _readable(src: Resources, user: UserRepresentation, query: Select, own_only: bool = False) -> Select:
        claim = src.model(CLAIM)
        query = query.add_columns(claim.c.employee_name.label("filed_by"))
        if own_only or "demo-editor" not in user.roles:
            query = query.where(claim.c.employee_id == user.id)
        return query

    def _editable(query: Select, db: Session, user: UserRepresentation) -> Select:
        return query.where(column("status") == "submitted")

    def _edit_payload(record: Row) -> dict:
        return {
            "source_id": str(record.id),
            "title": record.title,
            "description": record.description or "",
        }

    def _belongs_to_version(claim, line):
        return and_(line.c.claim_id == claim.c.id, line.c.claim_version == claim.c.version)

    def _claim_total(src: Resources, claim):
        item = src.model(ITEM)
        return select(func.sum(item.c.amount)).where(_belongs_to_version(claim, item)).scalar_subquery().label("amount")

    @register_data_source(
        name=EXPENSES,
        label="Travel expense reports",
        catalog=DATA_CATALOG,
        model=CLAIM,
        data_models=[ITEM],
        fields=[
            FieldDef("title", label="Trip purpose"),
            FieldDef("filed_by", label="Employee"),
            FieldDef("amount", label="Trip total", format="currency:EUR"),
            FieldDef("trip_start", label="Departure date"),
            FieldDef("trip_end", label="Return date"),
            FieldDef("status", label="Status", values={"submitted": "Filed"}),
            VERSION,
            FieldDef("changes", label="Changes"),
            FieldDef("description", label="Description"),
            FieldDef("created_at", label="Last submitted"),
        ],
        actions=[ActionDef(key="edit", label="Correct travel expense report", target=CHANGE_WORKFLOW, row_filter=_editable, payload=_edit_payload)],
    )
    def _expense_records_source(src: Resources, user: UserRepresentation, *, own_only: bool = False) -> Select:
        claim = src.model(CLAIM)
        query = select(
            claim.c.id, claim.c.title, claim.c.trip_start, claim.c.trip_end, _claim_total(src, claim), claim.c.status, claim.c.version,
            (claim.c.version - 1).label("changes"), claim.c.description, claim.c.created_at,
        ).where(claim.c.is_current)
        return _readable(src, user, query, own_only)

    @register_data_source(
        name=TRIP_ITEMS,
        label="Expenses",
        catalog=DATA_CATALOG,
        model=ITEM,
        data_models=[CLAIM],
        fields=[
            FieldDef("position", label="Position"),
            FieldDef("expense_date", label="Expense date"),
            CATEGORY,
            FieldDef("title", label="Description"),
            AMOUNT,
            FieldDef("receipt", label="Receipt", type="file"),
        ],
    )
    def _trip_items_source(
        src: Resources, user: UserRepresentation, *, expense_id: uuid.UUID | None = None, submission: uuid.UUID | None = None
    ) -> Select:
        claim, line = src.model(CLAIM), src.model(ITEM)
        query = select(line).join(claim, _belongs_to_version(claim, line)).where(claim.c.id == expense_id)
        query = query.where(claim.c.workflow_instance_id == submission if submission else claim.c.is_current)
        return _readable(src, user, query)

    @register_data_source(
        name=TRIP_CATEGORIES,
        label="Amount per category",
        catalog=DATA_CATALOG,
        key="id",
        data_models=[CLAIM, ITEM],
        fields=[CATEGORY, AMOUNT],
    )
    def _category_totals_source(
        src: Resources, user: UserRepresentation, *, since: datetime.datetime | None = None, own_only: bool = False
    ) -> Select:
        claim, line = src.model(CLAIM), src.model(ITEM)
        query = select(line.c.id, line.c.category, line.c.amount).join(claim, _belongs_to_version(claim, line)).where(claim.c.is_current)
        if since is not None:
            query = query.where(claim.c.created_at >= since)
        return _readable(src, user, query, own_only)

    @register_data_source(
        name=SUBMISSIONS,
        label="Expense claims",
        catalog=DATA_CATALOG,
        workflows=[CREATE_WORKFLOW, CHANGE_WORKFLOW],
        data_models=[CLAIM, ITEM],
        projections=[PROJECTION],
        key="id",
        instance_key="id",
        # Who gets a claim may also read the form it was entered with, and its receipt.
        task_data=True,
        fields=[
            FieldDef("title", label="Title"),
            AMOUNT,
            FieldDef("kind", label="Request type", values={"CREATE": "Original claim", "UPDATE": "Change request"}),
            VERSION,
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
    )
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
        instances, claims, facts = src.workflow_instances, src.model(CLAIM), src.projection(PROJECTION)
        query = (
            select(
                claims.c.workflow_instance_id.label("id"),
                claims.c.title,
                _claim_total(src, claims),
                claims.c.action.label("kind"),
                claims.c.version,
                instances.c.title.label("process"),
                instances.c.status,
                instances.c.created_at,
                claims.c.created_at.label("submitted_at"),
                instances.c.created_by_name,
                facts.c.runtime_hours,
                claims.c.change_reason.label("reason"),
            )
            # A submission survives deletion of its process. Only process details disappear.
            .join_from(claims, instances, claims.c.workflow_instance_id == instances.c.id, isouter=True)
            .outerjoin(facts, facts.c.workflow_instance_id == claims.c.workflow_instance_id)
        )
        if status is not None:
            query = query.where(instances.c.status == status)
        if since is not None:
            query = query.where(claims.c.created_at >= since)
        if kind is not None:
            query = query.where(claims.c.action == kind)
        if expense_id is not None:
            query = query.where(claims.c.id == expense_id)
        if current_only:
            # A change records the expense anew. This leaves out the versions it replaced.
            query = query.where(claims.c.is_current.is_(True))
        return _readable(src, user, query, own_only)

    @register_page(
        name="demo_expense_records",
        title="Travel expense reports",
        catalog=PAGE_CATALOG,
        roles=ROLES,
        sources=[EXPENSES, SUBMISSIONS, TRIP_ITEMS],
    )
    def _expense_records_page(page: Page) -> None:
        page.start_workflow(CREATE_WORKFLOW, label="Start travel expense report")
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
            submission = page.table(
                "history", source=SUBMISSIONS, params=history, title="Submission history",
                columns=["version", "kind", "submitted_at", "amount", "reason"], sort="version.desc", selectable=True, search=False,
            )
            page.table(
                "items", source=TRIP_ITEMS, params={**history, "submission": submission.key if submission else None},
                title="Expenses of the selected submission" if submission else "Expenses of the latest submission",
                search=False, sort="position.asc", columns=["expense_date", "category", "title", "amount", "receipt"],
            )
            page.submitted_forms(submission, title="Submitted form")

    @register_page(
        name="demo_expense_figures",
        title="Expense summary",
        catalog=PAGE_CATALOG,
        roles=ROLES,
        sources=[SUBMISSIONS, TRIP_CATEGORIES],
    )
    def _expense_figures(page: Page) -> None:
        since = page.date("since", label="Submitted since")
        params = {"since": since}
        if "demo-editor" in page.user.roles:
            params["own_only"] = page.checkbox("mine", label="Only my reports")
        # A change claims an expense anew, so amounts count each expense once: as it is now.
        current = {**params, "current_only": True}
        page.key_figure(label="Original claims", source=SUBMISSIONS, params={**params, "kind": "CREATE"})
        page.key_figure(label="Change requests", source=SUBMISSIONS, params={**params, "kind": "UPDATE"})
        page.key_figure(label="Current total amount", source=SUBMISSIONS, params=current, measure="sum", field="amount")
        page.key_figure(label="Average trip total", source=SUBMISSIONS, params=current, measure="avg", field="amount")
        page.key_figure(label="Average original claim duration (hours)", source=SUBMISSIONS, params=params, measure="avg", field="runtime_hours")
        # The chart over time gets the room: two thirds of the width.
        by_category, per_month = page.columns(1, 2)
        with by_category:
            page.chart(title="Amount per category", source=TRIP_CATEGORIES, params=params, group_by="category", measure="sum", field="amount")
        with per_month:
            page.chart(title="Submissions per month", source=SUBMISSIONS, params=params, group_by="submitted_at", bucket="month", kind="line")

    register_area(
        "demo_expenses",
        label="Travel expenses",
        catalog=PAGE_CATALOG,
        entries=[page_entry("demo_expense_records", label="Expense reports"), page_entry("demo_expense_figures", label="Reports")],
    )
