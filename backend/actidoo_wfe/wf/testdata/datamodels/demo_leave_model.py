# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import uuid
from datetime import date

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import WorkflowManagedMixin, extension_model_base
from actidoo_wfe.wf.registry_data_model import register_data_model

if settings.show_test_workflows:
    DemoBase = extension_model_base("demo")

    @register_data_model(name="DemoLeaveRequest")
    class LeaveRequest(DemoBase, WorkflowManagedMixin):
        """The request and its decision are versions of the same record."""

        _ext_table = "leave"
        __table_args__ = (UniqueConstraint("workflow_instance_id", "action", name="uq_demo_leave_step"),)
        employee_id: Mapped[uuid.UUID]
        submitted_on: Mapped[date]
        leave_start: Mapped[date]
        leave_end: Mapped[date]
        status: Mapped[str] = mapped_column(String(20))
