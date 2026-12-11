# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import events, repository_projection, service_application
from actidoo_wfe.wf.models import DataProjectionState, WorkflowInstance, WorkflowTimeEvent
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


def test_timer_recording_failure_rolls_back_the_firing_and_its_projection_request(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        workflow = _start(SessionLocal(), workflow_name="TestFlow_TimerEvent")
        before = _stored(workflow.workflow_instance_id).revision

        def fail_on_completion(db, event):
            if db.get(WorkflowInstance, event.instance_id).is_completed:
                repository_projection.request(db, [(event.instance_id, event.revision)], ["uncommitted_request"])
                raise RuntimeError("could not record the request")

        handlers = events.transactional_handlers[events.WorkflowInstanceStoredEvent]
        monkeypatch.setitem(events.transactional_handlers, events.WorkflowInstanceStoredEvent, [*handlers, fail_on_completion])
        workflow.trigger_timer_events(timer_bpmn_id="Event_0ud0839")

        stored = _stored(workflow.workflow_instance_id)
        # The test helper stored one revision to make the timer due.
        assert stored.revision == before + 1 and not stored.is_completed
        with SessionMaker() as observer:
            timer = observer.scalars(select(WorkflowTimeEvent).where(WorkflowTimeEvent.workflow_instance_id == stored.id)).one()
            assert timer.status == "error" and timer.last_error == "could not record the request"
            assert observer.get(DataProjectionState, (stored.id, "uncommitted_request")) is None
