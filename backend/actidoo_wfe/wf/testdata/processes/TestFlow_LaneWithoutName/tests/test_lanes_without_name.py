# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

WF_NAME = "TestFlow_LaneWithoutName"


def _start():
    return WorkflowDummy(
        db_session=SessionLocal(),
        users_with_roles={
            "initiator": ["wf-user"],
            "reviewer": ["wf-user", "wf-reviewer"],
            "other": ["wf-user"],
        },
        workflow_name=WF_NAME,
        start_user="initiator",
    )


def test_firstTask_isAssignedToInitiator_whenInitiatorLaneHasNoName(db_engine_ctx):
    with db_engine_ctx():
        wf = _start()
        task = wf.user("initiator").get_usertasks(wf.workflow_instance_id, 1)[0]
        assert task.assigned_to_me
        assert task.lane == "Lane_initiator"


def test_reviewTask_followsLaneRoles_whenLaneHasNoName(db_engine_ctx):
    with db_engine_ctx():
        wf = _start()
        wf.user("initiator").submit({"request": "laptop"}, wf.workflow_instance_id)
        wf.user("other").get_usertasks(wf.workflow_instance_id, 0)
        task = wf.user("reviewer").get_usertasks(wf.workflow_instance_id, 1)[0]
        assert task.name == "Form020_Review"
        assert task.lane == "Lane_review"


def test_reworkTask_isAssignedToInitiatorAgain_whenInitiatorLaneHasNoName(db_engine_ctx):
    with db_engine_ctx():
        wf = _start()
        wf.user("initiator").submit({"request": "laptop"}, wf.workflow_instance_id)
        wf.user("reviewer").assign_submit(wf.workflow_instance_id, {"rework": True})
        task = wf.user("initiator").get_usertasks(wf.workflow_instance_id, 1)[0]
        assert task.name == "Form010_Request"
        assert task.assigned_to_me
