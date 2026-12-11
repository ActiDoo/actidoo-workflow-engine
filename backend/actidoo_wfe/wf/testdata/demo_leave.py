# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Leave requests and demand reports for the demo area."""

import calendar
from datetime import date, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import String, func, select
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import Page, page_entry, register_area, register_page
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.types import WorkflowInstanceState

WORKFLOW = "TestFlowDemoLeave"
PROJECTION = "demo_leave"
LeaveFacts = extension_model_base("demo")


class LeaveRequest(LeaveFacts, ProjectionMixin):
    _ext_table = "leave_request"
    submitted_on: Mapped[date]
    leave_start: Mapped[date]
    leave_end: Mapped[date]
    days: Mapped[int]
    notice_days: Mapped[int]
    notice_band: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))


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


def _leave_facts(state: WorkflowInstanceState):
    completed = {task.task_name: task for task in state.tasks if task.status == "completed"}
    request = completed.get("RequestLeave")
    if not request or not request.completed_at:
        return
    submitted = request.completed_at
    if submitted.tzinfo is None:
        submitted = submitted.replace(tzinfo=timezone.utc)
    submitted_on = submitted.astimezone(ZoneInfo(settings.time_zone)).date()
    start = date.fromisoformat(request.data["leave_start"])
    end = date.fromisoformat(request.data["leave_end"])
    notice = (start - submitted_on).days
    review = completed.get("ReviewLeave")
    status = "cancelled" if state.status == "cancelled" else "pending"
    if review:
        status = review.data["decision"]
    yield LeaveRequest(
        row_key="request",
        submitted_on=submitted_on,
        leave_start=start,
        leave_end=end,
        days=(end - start).days + 1,
        notice_days=notice,
        notice_band=_notice_band(notice),
        status=status,
    )
    current = start
    while True:
        last = min(end, current.replace(day=calendar.monthrange(current.year, current.month)[1]))
        month = current.replace(day=1)
        yield LeaveMonth(row_key=month.isoformat(), month=month, days=(last - current).days + 1)
        if last == end:
            break
        current = last + timedelta(days=1)


def _mine(src, user):
    instances = src.workflow_instances
    request = src.projection(PROJECTION, LeaveRequest)
    return (
        select(request)
        .join(instances, instances.c.id == request.c.workflow_instance_id)
        .where(instances.c.created_by_id == user.id)
    )


def _notice(src, user):
    request = src.projection(PROJECTION, LeaveRequest)
    return select(request.c.notice_band, func.count().label("requests")).group_by(request.c.notice_band)


def _months(src, user):
    month = src.projection(PROJECTION, LeaveMonth)
    return select(month.c.month, func.sum(month.c.days).label("days")).group_by(month.c.month)


def _requests_page(page: Page):
    page.start_workflow(WORKFLOW, label="Request leave")
    chosen = page.table(
        "requests",
        source="demo_my_leave",
        columns=["submitted_on", "leave_start", "leave_end", "days", "notice_days", "status"],
        selectable=True,
        sort="submitted_on.desc",
        title="",
    )
    if chosen:
        page.submitted_forms(source="demo_my_leave", instance=chosen)


def _report_page(page: Page):
    page.paragraph(
        "The report includes all submitted requests, regardless of the decision. Days spanning two months count in their respective months."
    )
    page.key_figure(label="Submitted requests", source="demo_leave_notice", measure="sum", field="requests")
    page.key_figure(label="Requested calendar days", source="demo_leave_months", measure="sum", field="days")
    page.chart(
        title="Requests by notice period",
        source="demo_leave_notice",
        measure="sum",
        field="requests",
        group_by="notice_band",
    )
    page.chart(
        title="Requested calendar days by month",
        source="demo_leave_months",
        measure="sum",
        field="days",
        group_by="month",
        bucket="month",
    )


def register_demo_leave():
    register_catalog("demo_pages", Path(__file__).parent / "i18n")
    register_projection(name=PROJECTION, workflow=WORKFLOW, revision=1, tables=[LeaveRequest, LeaveMonth])(_leave_facts)
    register_data_source(
        name="demo_my_leave",
        label="My leave requests",
        catalog="demo_pages",
        workflows=[WORKFLOW],
        projections=[PROJECTION],
        key="workflow_instance_id",
        instance_key="workflow_instance_id",
        task_data=True,
        fields=[
            FieldDef("submitted_on", label="Submitted"),
            FieldDef("leave_start", label="First day of leave"),
            FieldDef("leave_end", label="Last day of leave"),
            FieldDef("days", label="Calendar days"),
            FieldDef("notice_days", label="Notice (days)"),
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
    )(_mine)
    register_data_source(
        name="demo_leave_notice",
        label="Requests by notice period",
        catalog="demo_pages",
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
            FieldDef("requests", type="number"),
        ],
    )(_notice)
    register_data_source(
        name="demo_leave_months",
        label="Requested calendar days by month",
        catalog="demo_pages",
        projections=[PROJECTION],
        key="month",
        fields=[FieldDef("month"), FieldDef("days", type="number")],
    )(_months)
    roles = ["demo-editor", "demo-viewer"]
    register_page(
        name="demo_leave_requests",
        title="My leave requests",
        catalog="demo_pages",
        roles=roles,
        sources=["demo_my_leave"],
    )(_requests_page)
    register_page(
        name="demo_leave_report",
        title="Leave analysis",
        catalog="demo_pages",
        roles=roles,
        sources=["demo_leave_notice", "demo_leave_months"],
    )(_report_page)
    register_area(
        "demo_leave",
        label="Leave",
        catalog="demo_pages",
        entries=[page_entry("demo_leave_requests"), page_entry("demo_leave_report", label="Reports")],
    )


if settings.show_test_workflows:
    register_demo_leave()
