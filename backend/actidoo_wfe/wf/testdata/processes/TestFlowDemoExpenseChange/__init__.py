# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.wf.repository_data_model import record_files
from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.testdata import demo_expenses
from actidoo_wfe.wf.validation_task_helper import ValidationTaskHelper

DATA_MODELS = ["DemoTravelExpenseClaim", "DemoTravelExpenseClaimItem"]


def validate_trip(vth: ValidationTaskHelper) -> None:
    demo_expenses.validate_correction(vth)
    demo_expenses.validate_trip(vth)


def service_demo_prefill_from_source(sth: ServiceTaskHelper):
    source_id = sth.task_data.get("source_id")
    if not source_id:
        return
    source = sth.get_model("DemoTravelExpenseClaim").get_current_by_id(sth.db, source_id)
    if source is None:
        return
    sth.set_workflow_instance_subtitle(source.title)
    sth.set_task_data_key("source_version", source.version)
    sth.set_task_data_key("trip_start", source.trip_start.isoformat())
    sth.set_task_data_key("trip_end", source.trip_end.isoformat())
    line = sth.get_model("DemoTravelExpenseClaimItem")
    items = sth.db.scalars(
        select(line).where(line.claim_id == source.id, line.claim_version == source.version).order_by(line.position)
    ).all()
    receipts = record_files(sth.db, "DemoTravelExpenseClaimItem", [(item.id, item.version) for item in items], ["receipt"])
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
    sth.set_task_data_key("line_items", lines)


def service_demo_persist_update(sth: ServiceTaskHelper):
    demo_expenses.persist_trip(sth, correction=True)


__all__ = [
    "DATA_MODELS",
    "service_demo_persist_update",
    "service_demo_prefill_from_source",
    "validate_trip",
]
