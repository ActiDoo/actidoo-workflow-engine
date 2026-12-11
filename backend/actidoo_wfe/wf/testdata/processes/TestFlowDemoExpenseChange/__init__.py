# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.wf.repository_data_model import record_files
from actidoo_wfe.wf.views import load_instance_state
from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.testdata.demo_expenses import (
    EXPENSE_CATEGORIES,
    persist_trip,
    validate_receipt_total,
    validate_trip,
)

DATA_MODELS = ["DemoExpense", "DemoTripItem", "DemoTripPeriod"]


def service_demo_prefill_from_source(sth: ServiceTaskHelper):
    source_id = sth.task_data.get("source_id")
    if not source_id:
        return
    source = sth.get_model("DemoExpense").get_current_by_id(sth.db, source_id)
    if source is None:
        return
    sth.set_workflow_instance_subtitle(source.title)
    period = sth.db.get(sth.get_model("DemoTripPeriod"), source.workflow_instance_id)
    if period:
        sth.set_task_data_key("trip_start", period.trip_start.isoformat())
        sth.set_task_data_key("trip_end", period.trip_end.isoformat())
        line = sth.get_model("DemoTripItem")
        items = sth.db.scalars(
            select(line).where(line.workflow_instance_id == source.workflow_instance_id).order_by(line.position)
        ).all()
        receipts = record_files(sth.db, "DemoTripItem", [(item.id, item.version) for item in items], ["receipt"])
        lines = []
        for item in items:
            row = {
                "expense_date": item.expense_date.isoformat(),
                "category": item.category,
                "item_description": item.title,
                "line_amount": float(item.amount),
            }
            files = receipts.get((item.id, item.version), {}).get("receipt", [])
            if files:
                row["receipt"] = files[0]
            lines.append(row)
    else:
        # Legacy claims had one receipt for an optional breakdown, and no travel dates.
        state = load_instance_state(sth.db, source.workflow_instance_id)
        entered = next((t.data for t in state.tasks if t.is_user_task and t.status == "completed"), {}) if state else {}
        category = source.category if source.category in EXPENSE_CATEGORIES else "Other"
        lines = [
            {"item_description": row["item_description"], "line_amount": row["line_amount"], "category": category}
            for row in entered.get("line_items") or []
        ]
        if not lines:
            lines = [{"category": category, "item_description": source.title, "line_amount": float(source.amount)}]
        files = record_files(sth.db, "DemoExpense", [(source.id, source.version)], ["receipt"])
        receipts = files.get((source.id, source.version), {}).get("receipt", [])
        if receipts:
            lines[0]["receipt"] = receipts[0]
    sth.set_task_data_key("line_items", lines)


def service_demo_persist_update(sth: ServiceTaskHelper):
    persist_trip(sth, correction=True)


__all__ = [
    "DATA_MODELS",
    "validate_receipt_total",
    "validate_trip",
    "service_demo_persist_update",
    "service_demo_prefill_from_source",
]
