# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import uuid

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.course import get_course_of_instance
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _start(db, workflow_name="TestFlowBff") -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"initiator": ["wf-user"]}, workflow_name=workflow_name, start_user="initiator")


def _course(db, workflow: WorkflowDummy, locale="en-US"):
    return get_course_of_instance(db, workflow.workflow_instance_id, locale)


def _full_name(db, workflow: WorkflowDummy) -> str:
    return db.scalar(select(WorkflowUser.full_name).where(WorkflowUser.id == workflow.user("initiator").user.id))


def test_the_course_lists_the_user_tasks_an_instance_reached(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)

        # The second form is predicted, but the instance has not reached it yet.
        (form1,) = _course(db, workflow)
        assert (form1.title, form1.lane, form1.status, form1.is_user_task) == ("Form 1", "Init Lane", "ready", True)
        assert form1.ready_at is not None
        assert (form1.completed_at, form1.completed_by_user_name) == (None, None)

        workflow.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)

        form1, form2 = _course(db, workflow)
        assert (form1.title, form1.status) == ("Form 1", "completed")
        assert form1.completed_by_user_name == _full_name(db, workflow)
        assert form1.completed_at >= form1.ready_at
        assert (form2.title, form2.status, form2.completed_at) == ("Form 2", "ready", None)


def test_a_failed_technical_step_appears_with_its_title_only(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        workflow.user("initiator").submit(task_data={**FORM1_DATA, "trigger_error": True}, workflow_instance_id=workflow.workflow_instance_id)

        form1, crash = _course(db, workflow)

        assert (form1.title, form1.status, form1.is_user_task) == ("Form 1", "completed", True)
        assert (crash.title, crash.status, crash.is_user_task) == ("Crash", "error", False)
        assert (crash.ready_at, crash.completed_at, crash.assigned_user_name, crash.completed_by_user_name) == (None, None, None, None)


def test_every_instance_of_a_repeated_task_is_a_step(db_engine_ctx, mock_send_text_mail):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlow_MultiInstance")
        initiator = workflow.user("initiator")

        parallel = _course(db, workflow)
        assert [step.status for step in parallel] == ["ready"] * 3
        assert len({step.task_id for step in parallel}) == 3

        for task in initiator.get_usertasks(workflow.workflow_instance_id, 3):
            initiator.assign_task(task_id=task.id)
            initiator.submit(task_id=task.id, task_data={"myTestField": "testvalue"}, workflow_instance_id=workflow.workflow_instance_id)

        # The next task became ready in the same second; what is done comes first.
        steps = _course(db, workflow)
        assert [step.status for step in steps] == ["completed"] * 3 + ["ready"]
        assert {step.assigned_user_name for step in steps[:3]} == {_full_name(db, workflow)}


def test_titles_follow_the_locale(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlow_Translation")

        (english,) = _course(db, workflow, locale="en-US")
        (german,) = _course(db, workflow, locale="de-DE")

        assert english.title == "The first task"
        assert german.title == "Die erste Aufgabe"
        assert english.task_id == german.task_id


def test_an_unknown_instance_has_no_course(db_engine_ctx):
    with db_engine_ctx():
        assert get_course_of_instance(SessionLocal(), uuid.uuid4(), "en-US") == []
