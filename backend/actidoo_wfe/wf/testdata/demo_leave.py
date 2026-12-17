# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Leave requests and demand reports for the demo area."""

import calendar
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import Select, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf import events, views
from actidoo_wfe.wf.extensions import (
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

if settings.show_test_workflows:
    from actidoo_wfe.wf.testdata.datamodels.demo_leave_model import LeaveRequest

    CATALOG = "demo_pages"
    ROLES = ["demo-editor", "demo-viewer"]
    WORKFLOW = "TestFlowDemoLeave"
    REQUEST = "DemoLeaveRequest"
    PROJECTION = "demo_leave"
    MY_LEAVE = "demo_my_leave"
    LEAVE_NOTICE = "demo_leave_notice"
    LEAVE_MONTHS = "demo_leave_months"

    register_catalog(CATALOG, Path(__file__).parent / "i18n")
    LeaveFacts = extension_model_base("demo")

    class LeaveNotice(LeaveFacts, ProjectionMixin):
        _ext_table = "leave_notice"
        notice_band: Mapped[str | None] = mapped_column(String(20))

    class LeaveMonth(LeaveFacts, ProjectionMixin):
        _ext_table = "leave_month"
        month: Mapped[date]
        days: Mapped[int]

    def _notice_band(days: int) -> str:
        if days < 0:
            return "late"
        if days < 7:
            return "week"
        if days < 30:
            return "month"
        return "early"

    @events.transactional_event_handler(events.WorkflowInstanceStoredEvent)
    def _record_outcome(db: Session, event: events.WorkflowInstanceStoredEvent) -> None:
        # A cancellation does not run a service task. Handle both possible ends
        # of a pending request here, in the same transaction as the workflow.
        if event.workflow_name != WORKFLOW:
            return
        state = views.load_instance_state(db, event.instance_id)
        if state is None:
            return
        review = next((t for t in state.tasks if t.task_name == "ReviewLeave"), None)
        if review is None or review.status not in ("completed", "cancelled"):
            return
        request = db.scalar(select(LeaveRequest).where(LeaveRequest.workflow_instance_id == event.instance_id, LeaveRequest.is_current))
        if request is None or request.status != "pending":
            return
        status = review.data.get("decision") if review.status == "completed" else "cancelled"
        if not status:
            return
        db.add(LeaveRequest(
            id=request.id, workflow_instance_id=event.instance_id, action="UPDATE",
            title=request.title, employee_id=request.employee_id, submitted_on=request.submitted_on,
            leave_start=request.leave_start, leave_end=request.leave_end, status=status,
        ))

    @register_projection(name=PROJECTION, workflow=WORKFLOW, revision=2, tables=[LeaveNotice, LeaveMonth])
    def _leave_facts(state: WorkflowInstanceState) -> Iterator[LeaveNotice | LeaveMonth]:
        completed = {task.task_name: task for task in state.tasks if task.status == "completed"}
        request = completed.get("RequestLeave")
        if request is None:
            return
        recorded = completed.get("RecordLeave")
        submitted_on = date.fromisoformat(recorded.data["submitted_on"]) if recorded and recorded.data.get("submitted_on") else None
        start = date.fromisoformat(request.data["leave_start"]) if request.data.get("leave_start") else None
        end = date.fromisoformat(request.data["leave_end"]) if request.data.get("leave_end") else None
        band = _notice_band((start - submitted_on).days) if start and submitted_on else None
        yield LeaveNotice(row_key="request", notice_band=band)
        if not start or not end or end < start:
            return
        current = start
        while True:
            last = min(end, current.replace(day=calendar.monthrange(current.year, current.month)[1]))
            month = current.replace(day=1)
            yield LeaveMonth(row_key=month.isoformat(), month=month, days=(last - current).days + 1)
            if last == end:
                break
            current = last + timedelta(days=1)

    @register_data_source(
        name=MY_LEAVE,
        label="My leave requests",
        catalog=CATALOG,
        workflows=[WORKFLOW],
        model=REQUEST,
        instance_key="workflow_instance_id",
        task_data=True,
        fields=[
            FieldDef("submitted_on", label="Submitted"),
            FieldDef("leave_start", label="First day of leave"),
            FieldDef("leave_end", label="Last day of leave"),
            FieldDef("days", label="Calendar days"),
            FieldDef("notice_days", type="number", label="Notice (days)"),
            FieldDef(
                "status",
                label="Status",
                values={
                    "pending": "Pending review",
                    "approved": "Approved",
                    "declined": "Declined",
                    "cancelled": "Cancelled",
                },
            ),
        ],
    )
    def _mine(src: Resources, user: UserRepresentation) -> Select:
        request = src.model(REQUEST)
        return select(
            request,
            (func.datediff(request.c.leave_end, request.c.leave_start) + 1).label("days"),
            func.datediff(request.c.leave_start, request.c.submitted_on).label("notice_days"),
        ).where(request.c.is_current, request.c.employee_id == user.id)

    @register_data_source(
        name=LEAVE_NOTICE,
        label="Requests by notice period",
        catalog=CATALOG,
        projections=[PROJECTION],
        key="notice_band",
        fields=[
            FieldDef(
                "notice_band",
                values={
                    "late": "After leave started",
                    "week": "0–6 days",
                    "month": "7–29 days",
                    "early": "30 days or more",
                },
            ),
            FieldDef("requests"),
        ],
    )
    def _notice(src: Resources, user: UserRepresentation) -> Select:
        request = src.projection(PROJECTION, LeaveNotice)
        return select(request.c.notice_band, func.count().label("requests")).group_by(request.c.notice_band)

    @register_data_source(
        name=LEAVE_MONTHS,
        label="Requested calendar days by month",
        catalog=CATALOG,
        projections=[PROJECTION],
        key="month",
        fields=[FieldDef("month"), FieldDef("days")],
    )
    def _months(src: Resources, user: UserRepresentation) -> Select:
        month = src.projection(PROJECTION, LeaveMonth)
        return select(month.c.month, func.sum(month.c.days).label("days")).group_by(month.c.month)

    @register_page(
        name="demo_leave_requests",
        title="My leave requests",
        catalog=CATALOG,
        roles=ROLES,
        sources=[MY_LEAVE],
    )
    def _requests_page(page: Page) -> None:
        page.start_workflow(WORKFLOW, label="Request leave")
        chosen = page.table(
            "requests",
            source=MY_LEAVE,
            columns=["submitted_on", "leave_start", "leave_end", "days", "notice_days", "status"],
            selectable=True,
            sort="submitted_on.desc",
            title="",
        )
        page.submitted_forms(chosen)

    @register_page(
        name="demo_leave_report",
        title="Leave analysis",
        catalog=CATALOG,
        roles=ROLES,
        sources=[LEAVE_NOTICE, LEAVE_MONTHS],
    )
    def _report_page(page: Page) -> None:
        page.paragraph(
            "The report includes all submitted requests, regardless of the decision. Days spanning two months count in their respective months."
        )
        page.key_figure(label="Submitted requests", source=LEAVE_NOTICE, measure="sum", field="requests")
        page.key_figure(label="Requested calendar days", source=LEAVE_MONTHS, measure="sum", field="days")
        page.chart(
            title="Requests by notice period",
            source=LEAVE_NOTICE,
            measure="sum",
            field="requests",
            group_by="notice_band",
        )
        page.chart(
            title="Requested calendar days by month",
            source=LEAVE_MONTHS,
            measure="sum",
            field="days",
            group_by="month",
            bucket="month",
        )

    register_area(
        "demo_leave",
        label="Leave",
        catalog=CATALOG,
        entries=[page_entry("demo_leave_requests"), page_entry("demo_leave_report", label="Reports")],
    )
