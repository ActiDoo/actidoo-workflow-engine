# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Demo page: the expense claims, narrowed by status and start, on two tabs.

One tab lists the claims with the course of the selected one, the other shows
figures and charts over the same claims. The demo area puts the page into the
menu, next to the records the claims wrote and the start of a new claim.
"""

from pathlib import Path

from actidoo_wfe.i18n import register_catalog
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.service_pages import Page, course, page_entry, record_overview, register_area, register_page, workflow_start_entry

SOURCE = "demo_expense_claims"
EXPENSES = "demo_expenses"


def _expenses(page: Page) -> None:
    # The description is long: the table leaves it out, the opened expense shows it.
    record_overview(page, source=EXPENSES, columns=["title", "amount", "category", "status", "created_at", "receipt"])


def _expense_claims(page: Page) -> None:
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
            selectable=True,
            sort="created_at.desc",
        )
        course(page, source=SOURCE, params=params, instance=selected, title="Course")
        page.start_workflow("TestFlowDemoExpenseCreate", label="Enter an expense")
        return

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


def register_demo_expense_claims() -> None:
    register_catalog("demo_pages", Path(__file__).parent / "i18n")
    register_page(
        name="demo_expense_claims",
        title="Expense claims",
        catalog="demo_pages",
        roles=["demo-viewer", "demo-editor"],
        sources=[SOURCE],
    )(_expense_claims)
    register_page(name="demo_expense_records", title="Demo Expenses", catalog="demo_pages", roles=["demo-viewer", "demo-editor"], sources=[EXPENSES])(_expenses)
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


# The scan imports this module in production too; the demo must not appear there.
if settings.show_test_workflows:
    register_demo_expense_claims()
