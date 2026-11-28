# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The stored state of a workflow instance, as the other modules get it."""

import uuid

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf.exceptions import WorkflowInstanceBusyException
from actidoo_wfe.wf.models import WorkflowInstance, workflow_view_instances
from actidoo_wfe.wf.repository_projection import lock_instance_revision
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from actidoo_wfe.wf.views import load_instance_state

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _start(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"initiator": ["wf-user"]}, workflow_name="TestFlowBff", start_user="initiator")


def _tasks(state) -> list[tuple]:
    return [(task.task_name, task.status, task.is_user_task) for task in state.tasks]


def test_the_state_shows_the_instance_as_the_views_do_with_the_tasks_it_reached(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        instance_id = workflow.workflow_instance_id

        state = load_instance_state(db, instance_id)

        view = dict(db.execute(select(workflow_view_instances).where(workflow_view_instances.c.id == instance_id)).mappings().one())
        assert {name: getattr(state, name) for name in view} == view
        assert (state.workflow_name, state.status, state.created_by_name) == ("TestFlowBff", "running", workflow.user("initiator").user.full_name)
        # The form that is waiting, and not the one the engine only expects to follow.
        assert [task for task in _tasks(state) if task[2]] == [("Form1", "ready", True)]
        assert next(task.title for task in state.tasks if task.is_user_task) == "Form 1"
        # The technical steps it passed are among the tasks as well.
        assert ("StartEvent_bff", "completed", False) in _tasks(state)
        assert load_instance_state(db, uuid.uuid4()) is None


def test_the_state_follows_a_change_with_the_data_that_was_submitted(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        instance_id = workflow.workflow_instance_id
        before = load_instance_state(db, instance_id)

        workflow.user("initiator").submit(task_data={**FORM1_DATA, "trigger_error": True}, workflow_instance_id=instance_id)
        state = load_instance_state(db, instance_id)

        assert state.revision > before.revision
        form1 = next(task for task in state.tasks if task.task_name == "Form1")
        assert (form1.status, form1.data["short_code"], form1.completed_by_user_id) == ("completed", "abc", workflow.user("initiator").user.id)
        # A technical step is among the tasks as well, here the one that failed.
        assert ("CrashTask", "error", False) in _tasks(state)
        assert (state.has_error, isinstance(state.data, dict)) == (True, True)


def test_the_revision_is_held_against_a_store_and_not_to_be_had_during_one(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        instance_id = workflow.workflow_instance_id
        revision = load_instance_state(db, instance_id).revision
        db.rollback()

        assert lock_instance_revision(db, instance_id) == revision
        assert lock_instance_revision(db, uuid.uuid4()) is None
        db.rollback()

        with SessionMaker() as storing:
            storing.execute(select(WorkflowInstance.id).where(WorkflowInstance.id == instance_id).with_for_update()).all()
            with pytest.raises(WorkflowInstanceBusyException):
                lock_instance_revision(db, instance_id)
            db.rollback()
