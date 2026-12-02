# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.bff.bff_user_schema import GetWorkflowInstancesWithTasksResponse
from actidoo_wfe.wf.models import WorkflowInstanceTask
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def _instance_in_list(workflow, state):
    client = Client()
    with override_get_user(client=client, user=workflow.user("initiator").user), disable_role_check(client):
        url = client.root_client.app.url_path_for("get_workflow_instances_with_tasks", state=state)
        response = client.root_client.post(url, json={})
    assert response.status_code == 200
    parsed = GetWorkflowInstancesWithTasksResponse.model_validate(response.json())
    return next(i for i in parsed.ITEMS if i.id == workflow.workflow_instance_id)


def test_task_list_carries_the_task_dates(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"]},
            workflow_name="TestFlow_TaskDates",
            start_user="initiator",
        )
        user = workflow.user("initiator")
        user.submit(task_data={}, workflow_instance_id=workflow.workflow_instance_id, task_name="Form010_Start")
        user.submit(task_data={}, workflow_instance_id=workflow.workflow_instance_id, task_name="Form030_Before")

        rows = {
            row.name: row
            for row in db.execute(
                select(WorkflowInstanceTask).where(
                    WorkflowInstanceTask.workflow_instance_id == workflow.workflow_instance_id,
                ),
            ).scalars()
        }

        ready = _instance_in_list(workflow, "ready")
        assert {t.name for t in ready.active_tasks} == {"Form020_Parallel", "Form040_After"}
        for task in ready.active_tasks:
            assert task.created_at == rows[task.name].created_at
            assert task.completed_at is None

        completed = _instance_in_list(workflow, "completed")
        assert {t.name for t in completed.completed_tasks} == {"Form010_Start", "Form030_Before"}
        for task in completed.completed_tasks:
            assert task.created_at == rows[task.name].created_at
            assert task.completed_at == rows[task.name].completed_at
            assert task.completed_at is not None
