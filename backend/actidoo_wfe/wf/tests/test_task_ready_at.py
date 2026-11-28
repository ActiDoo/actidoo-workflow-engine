# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.models import WorkflowInstanceTask
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _ready_at_by_task(db, workflow_instance_id):
    db.expire_all()
    rows = db.execute(
        select(WorkflowInstanceTask.name, WorkflowInstanceTask.ready_at).where(WorkflowInstanceTask.workflow_instance_id == workflow_instance_id),
    )
    return {row.name: row.ready_at for row in rows}


def test_ready_at_is_set_when_a_task_becomes_ready_and_kept_afterwards(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"]},
            workflow_name="TestFlowBff",
            start_user="initiator",
        )

        ready_at = _ready_at_by_task(db, workflow.workflow_instance_id)
        form1_ready_at = ready_at["Form1"]
        assert form1_ready_at is not None
        # The second form is only predicted so far.
        assert ready_at.get("Form2") is None

        workflow.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)

        ready_at = _ready_at_by_task(db, workflow.workflow_instance_id)
        assert ready_at["Form1"] == form1_ready_at
        assert ready_at["Form2"] is not None
