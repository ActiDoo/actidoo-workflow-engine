# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import pytest

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.exceptions import UserMayNotStartWorkflowException
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

WF_NAME = "TestFlowStartWithIncomingMessage"

FILL_FORM_DATA = {
    "request_title": "Example Service Request",
    "reference_number": 5,
    "effort_hours": 10,
    "reviewer_email": "reviewer@example.com",
}

NOT_APPROVE_FORM_DATA = {
    "approve": "no",
}

APPROVE_FORM_DATA = {
    "approve": "yes",
}


def test_incoming_message_workflow_happy_path(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()

        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "reviewer@example.com": ["wf-user"],
            },
            service_users_with_roles={
                "initiator": ["wf-api"],
            },
        )

        workflow.service_user("initiator").send_message(
            message_name="testflow_start_with_incoming_message_start",
            data=dict(FILL_FORM_DATA),
            correlation_key="",
        )
        workflow.auto_set_workflow_instance_id()

        workflow.user("reviewer@example.com").get_usertasks(workflow.workflow_instance_id, 1)
        workflow.user("reviewer@example.com").assign_submit(workflow.workflow_instance_id, NOT_APPROVE_FORM_DATA)
        workflow.user("reviewer@example.com").get_usertasks(workflow.workflow_instance_id, 0)

        subscriptions = workflow.get_message_subscriptions()
        assert len(subscriptions) == 1

        workflow.service_user("initiator").send_message(
            message_name="testflow_start_with_incoming_message_resubmit",
            data=dict(FILL_FORM_DATA),
            correlation_key=subscriptions[0].correlation_key,
        )

        workflow.user("reviewer@example.com").get_usertasks(workflow.workflow_instance_id, 1)
        workflow.user("reviewer@example.com").assign_submit(workflow.workflow_instance_id, APPROVE_FORM_DATA)
        workflow.user("reviewer@example.com").get_usertasks(workflow.workflow_instance_id, 0)


def test_message_started_workflow_cannot_be_started_manually(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()

        workflow = WorkflowDummy(db_session=db, users_with_roles={"user": ["wf-user"]})
        user_id = workflow.user("user").user.id

        listed = {w.name: w for w in service_application.get_allowed_workflows_to_start(db=db, user_id=user_id)}
        assert listed[WF_NAME].manual_start is False
        assert listed["TestFlowBasicStart"].manual_start is True

        with pytest.raises(UserMayNotStartWorkflowException):
            service_application.start_workflow(db=db, name=WF_NAME, user_id=user_id)
        with pytest.raises(UserMayNotStartWorkflowException):
            service_application.get_workflow_preview(db=db, name=WF_NAME, user_id=user_id)
