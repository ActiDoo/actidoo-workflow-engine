# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.models import WorkflowInstance
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _stored(workflow_instance_id) -> WorkflowInstance:
    """The committed instance row, read in a session of its own."""
    with SessionMaker() as session:
        return session.execute(select(WorkflowInstance).where(WorkflowInstance.id == workflow_instance_id)).scalar_one()


def _start(db, workflow_name="TestFlowBff") -> WorkflowDummy:
    return WorkflowDummy(
        db_session=db,
        users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
        workflow_name=workflow_name,
        start_user="initiator",
    )


def test_every_store_gives_the_instance_a_higher_revision(db_engine_ctx):
    with db_engine_ctx():
        workflow = _start(SessionLocal())
        started = _stored(workflow.workflow_instance_id).revision

        workflow.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)
        submitted = _stored(workflow.workflow_instance_id).revision

        assert started >= 1
        assert submitted > started


def test_a_cancellation_is_stored_with_a_revision_of_its_own(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        before = _stored(workflow.workflow_instance_id).revision

        service_application.admin_cancel_workflow(
            db=db,
            user_id=workflow.user("admin").user.id,
            workflow_instance_id=workflow.workflow_instance_id,
            reason="started by mistake",
        )
        db.commit()

        cancelled = _stored(workflow.workflow_instance_id)
        assert cancelled.revision > before
        # Who cancelled and why is written after the store; it belongs to the same stored state.
        assert cancelled.cancelled_by_id == workflow.user("admin").user.id
        assert cancelled.cancel_reason == "started by mistake"


def test_a_fired_timer_gives_the_instance_a_higher_revision(db_engine_ctx, mock_send_text_mail):
    with db_engine_ctx():
        workflow = _start(SessionLocal(), workflow_name="TestFlow_TimerEvent")
        before = _stored(workflow.workflow_instance_id).revision

        workflow.trigger_timer_events(timer_bpmn_id="Event_0ud0839")

        assert _stored(workflow.workflow_instance_id).revision > before
