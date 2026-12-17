# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from actidoo_wfe.i18n import translate_label
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.validation_task_helper import ValidationTaskHelper

DATA_MODELS = ["DemoLeaveRequest"]


def validate_leave_end(vth: ValidationTaskHelper) -> None:
    start = vth.form_data.get("leave_start")
    if isinstance(start, str) and isinstance(vth.value, str) and vth.value < start:
        vth.raise_error(translate_label("Leave must end on or after its first day.", "demo_pages", vth.locale))


def service_record_leave(sth: ServiceTaskHelper) -> None:
    model = sth.get_model("DemoLeaveRequest")
    with sth.db.begin_nested():
        request = sth.db.scalar(select(model).where(model.workflow_instance_id == sth.workflow_instance_id, model.is_current))
        if request is None:
            sent = sth.get_task("RequestLeave")
            day = datetime.fromtimestamp(sent.last_state_change, ZoneInfo(settings.time_zone)).date()
            employee = sth.get_created_by()
            request = model(
                title=(employee.full_name or "")[:200],
                employee_id=employee.id,
                workflow_instance_id=sth.workflow_instance_id,
                action="CREATE",
                submitted_on=day,
                leave_start=date.fromisoformat(sth.task_data["leave_start"]),
                leave_end=date.fromisoformat(sth.task_data["leave_end"]),
                status="pending",
            )
            sth.db.add(request)
        # A rebuild may run years later in a different time zone.
        sth.set_task_data_key("submitted_on", request.submitted_on.isoformat())
