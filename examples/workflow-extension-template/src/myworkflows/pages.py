# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Example page: the customer onboardings, where each one waits, and figures over them.

A data source delivers the records, a page shows them on two tabs, and an area
puts the page into the menu next to the start of a new onboarding. All labels
are message ids; the catalog registered here translates them.
"""

from __future__ import annotations

import datetime
from pathlib import Path

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.wf.service_data_sources import (
    ActionDef,
    FieldDef,
    Resources,
    register_data_source,
)
from actidoo_wfe.wf.service_pages import (
    Page,
    course,
    page_entry,
    register_area,
    register_page,
    workflow_start_entry,
)
from actidoo_wfe.wf.types import UserRepresentation
from sqlalchemy import Row, Select, and_, column, func, select
from sqlalchemy.orm import Session

WORKFLOW = "CustomerOnboarding"
SOURCE = "onboardings"
CATALOG = "myworkflows"

# The translations live in i18n/locales/<locale>/LC_MESSAGES/myworkflows.po.
register_catalog(CATALOG, Path(__file__).parent / "i18n")


def _completed(query: Select, db: Session, user: UserRepresentation) -> Select:
    """Only a completed onboarding offers to onboard the customer again."""
    return query.where(column("status") == "completed")


def _same_customer(record: Row) -> dict:
    """What the follow-up onboarding starts with: the customer of the record."""
    return {"company": record.customer}


@register_data_source(
    name=SOURCE,
    label="Onboardings",
    catalog=CATALOG,
    workflows=[WORKFLOW],
    key="id",
    instance_key="id",
    # Who gets an onboarding may also read the forms that were submitted for it.
    task_data=True,
    fields=[
        FieldDef("customer", label="Customer"),
        # The view delivers a code; the table and the charts show its label.
        FieldDef("status", label="Status", values={"running": "Running", "completed": "Completed", "cancelled": "Cancelled"}),
        FieldDef("waits_for", label="Waits for"),
        FieldDef("waits_with", label="Waits with"),
        # The day is enough in a list; the course shows the times.
        FieldDef("created_at", label="Started", type="date"),
        FieldDef("created_by_name", label="Started by"),
        FieldDef("duration_days", label="Duration (days)", type="number"),
    ],
    actions=[ActionDef(key="again", label="Onboard again", target=WORKFLOW, row_filter=_completed, payload=_same_customer)],
)
def onboardings(src: Resources, user: UserRepresentation, *, status: str | None = None, since: datetime.datetime | None = None) -> Select:
    instances, tasks = src.workflow_instances, src.user_tasks
    query = select(
        instances.c.id,
        # The workflow names each onboarding after its customer.
        instances.c.subtitle.label("customer"),
        instances.c.status,
        tasks.c.title.label("waits_for"),
        # Whoever took the task, or else the lane whose members may take it.
        func.coalesce(tasks.c.assigned_user_name, tasks.c.lane).label("waits_with"),
        instances.c.created_at,
        instances.c.created_by_name,
        func.datediff(instances.c.ended_at, instances.c.created_at).label("duration_days"),
    ).join_from(
        instances,
        tasks,
        # The user task that is ready. This workflow has at most one at a time, so a record stays one row.
        and_(tasks.c.workflow_instance_id == instances.c.id, tasks.c.status == "ready"),
        isouter=True,
    )
    # The owners of the workflow follow every onboarding. Everyone else gets their own.
    if "wf-owner" not in user.roles:
        query = query.where(instances.c.created_by_id == user.id)
    if status is not None:
        query = query.where(instances.c.status == status)
    if since is not None:
        query = query.where(instances.c.created_at >= since)
    return query


@register_page(name="onboardings", title="Onboardings", catalog=CATALOG, roles=["wf-user"], sources=[SOURCE])
def onboardings_page(page: Page) -> None:
    page.paragraph("Owners of the workflow see every onboarding, everyone else their own.")
    status = page.select(
        "status",
        label="Status",
        options=[("", "All"), ("running", "Running"), ("completed", "Completed"), ("cancelled", "Cancelled")],
    )
    # A filter that is needed less often waits in a section the user opens.
    with page.expander("More filters"):
        since = page.date("since", label="Started since")
    params = {"status": status or None, "since": since}

    if page.tabs("view", options=[("list", "List"), ("figures", "Figures")]) == "list":
        # The list keeps two thirds of the width, the course of the selected onboarding stands beside it.
        list_column, course_column = page.columns(2, 1)
        with list_column:
            selected = page.table(
                "onboardings",
                source=SOURCE,
                params=params,
                columns=["customer", "status", "waits_for", "created_at"],
                selectable=True,
                sort="created_at.desc",
            )
            page.start_workflow(WORKFLOW, label="Start an onboarding")
        with course_column:
            # The steps of the selected onboarding; a completed step opens the form that was submitted.
            course(page, source=SOURCE, params=params, instance=selected, title="Course", empty="Select an onboarding to see its course.")
        return

    page.key_figure(label="Onboardings", source=SOURCE, params=params)
    page.key_figure(label="Still running", source=SOURCE, params={**params, "status": "running"})
    page.key_figure(label="Average duration in days", source=SOURCE, params=params, measure="avg", field="duration_days")
    # The chart over time gets the room: two thirds of the width.
    per_month, by_status = page.columns(2, 1)
    with per_month:
        page.chart(title="Started per month", source=SOURCE, params=params, group_by="created_at", bucket="month", kind="line")
    with by_status:
        page.chart(title="By status", source=SOURCE, params=params, group_by="status")


register_area(
    "onboarding",
    label="Onboarding",
    catalog=CATALOG,
    entries=[page_entry("onboardings"), workflow_start_entry(WORKFLOW, label="Start an onboarding")],
)
