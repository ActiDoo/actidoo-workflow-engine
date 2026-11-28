# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import base64
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, setup_db
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.settings import settings
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.bff import bff_admin, tables
from actidoo_wfe.wf.bff.bff_admin_schema import (
    CancelWorkflowInstanceResponse,
    GetAllTasksResponse,
    GetAllUsersResponse,
    GetAllWorkflowInstancesResponse,
    GetSingleTaskResponse,
    GetSystemInformationResponse,
    GetUserDetailResponse,
    SearchUsersResponse,
)
from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from actidoo_wfe.wf.types import ReducedWorkflowInstanceResponse, WorkflowStateResponse

log: logging.Logger = logging.getLogger(__name__)

setup_db(settings=settings)

WF_NAME = "TestFlowBff"
FORM1_DATA_MIN = {"required_text": "ok", "short_code": "abc", "trigger_error": False}
FORM1_DATA_TRIGGER_ERROR = {"required_text": "ok", "short_code": "abc", "trigger_error": True}
FORM2_DATA = {"confirmation": "done"}


def _png_attachment():
    png_path = Path(__file__).parent.parent.parent / "TestFlowFormUploads" / "tests" / "test.png"
    encoded = base64.b64encode(png_path.read_bytes()).decode("utf-8")
    return {"datauri": f"data:image/png;name=test.png;base64,{encoded}"}


def _create_completed_workflow(db):
    """Start TestFlowBff and submit both forms so the instance ends in the normal end state."""
    workflow = WorkflowDummy(
        db_session=db,
        users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
        workflow_name=WF_NAME,
        start_user="initiator",
    )
    workflow.user("initiator").submit(
        task_data=FORM1_DATA_MIN,
        workflow_instance_id=workflow.workflow_instance_id,
    )
    workflow.user("initiator").submit(
        task_data=FORM2_DATA,
        workflow_instance_id=workflow.workflow_instance_id,
    )
    return workflow


# ---------------------------------------------------------------------------
# task / workflow listings
# ---------------------------------------------------------------------------


def test_admin_get_all_tasks(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_all_tasks",
                json={},
                cls=GetAllTasksResponse,
            )

        assert len(json_resp.ITEMS) > 0
        assert any(t.completed_at is not None for t in json_resp.ITEMS)


def test_admin_get_all_workflow_instances(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_all_workflow_instances",
                json={},
                cls=GetAllWorkflowInstancesResponse,
            )

        assert len(json_resp.ITEMS) > 0
        # the details header prints when the instance was finished
        item = next(x for x in json_resp.ITEMS if x.id == workflow.workflow_instance_id)
        assert item.is_completed
        assert item.completed_at is not None
        assert item.created_at <= item.completed_at
        assert item.cancelled_by is None


def test_cancel_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        assert workflow.workflow_instance_id is not None

        client = Client()
        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_cancel_workflow_instance",
                json={"workflow_instance_id": str(workflow.workflow_instance_id), "reason": "test"},
                cls=CancelWorkflowInstanceResponse,
            )

        assert status == 200

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_all_tasks",
                json={},
                cls=GetAllTasksResponse,
            )

        assert len(json_resp.ITEMS) > 0
        assert any(x.state_cancelled for x in json_resp.ITEMS)


def _cancel(client, workflow, reason="test"):
    with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
        return client.post(
            name="bff_admin_cancel_workflow_instance",
            json={"workflow_instance_id": str(workflow.workflow_instance_id), "reason": reason},
        )


def _tasks_of(client, workflow):
    with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
        _, json_resp = client.post(
            name="bff_admin_get_all_tasks",
            json={},
            cls=GetAllTasksResponse,
        )
    return [t for t in json_resp.ITEMS if t.workflow_instance.id == workflow.workflow_instance_id]


def test_cancel_completed_workflow_is_refused(db_engine_ctx):
    """A completed instance has nothing left to cancel and must not be reported as cancelled."""
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        status, json_resp = _cancel(client=client, workflow=workflow)

        assert status == 409
        assert json_resp["code"] == "workflow_instance_already_finished"

        tasks = _tasks_of(client=client, workflow=workflow)
        assert len(tasks) > 0
        assert not any(t.state_cancelled for t in tasks)


def test_cancel_workflow_twice_is_refused(db_engine_ctx):
    """The second cancel finds no unfinished task left and is refused."""
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _cancel(client=client, workflow=workflow)
        assert status == 200

        status, json_resp = _cancel(client=client, workflow=workflow)
        assert status == 409
        assert json_resp["code"] == "workflow_instance_already_finished"


def test_cancel_workflow_with_erroneous_task(db_engine_ctx):
    """A workflow stuck on a failed service task is still running and stays cancellable."""
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        workflow.user("initiator").submit(
            task_data=FORM1_DATA_TRIGGER_ERROR,
            workflow_instance_id=workflow.workflow_instance_id,
        )
        client = Client()

        status, _ = _cancel(client=client, workflow=workflow)

        assert status == 200
        assert any(t.state_cancelled for t in _tasks_of(client=client, workflow=workflow))


def test_cancel_workflow_records_who_and_why(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _cancel(client=client, workflow=workflow, reason="started by mistake")
        assert status == 200

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            _, json_resp = client.post(
                name="bff_admin_get_all_workflow_instances",
                json={},
                cls=GetAllWorkflowInstancesResponse,
            )
        item = next(x for x in json_resp.ITEMS if x.id == workflow.workflow_instance_id)
        assert item.cancelled_by.id == workflow.user("admin").user.id
        assert item.cancel_reason == "started by mistake"
        assert item.completed_at is not None


@pytest.mark.parametrize("reason", ["  ", "x" * 1001])
def test_cancel_workflow_without_reason_or_with_too_long_reason_is_refused(db_engine_ctx, reason):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _cancel(client=client, workflow=workflow, reason=reason)

        assert status == 422
        assert not any(t.state_cancelled for t in _tasks_of(client=client, workflow=workflow))


# ---------------------------------------------------------------------------
# delete workflow
# ---------------------------------------------------------------------------


def _delete(client, workflow, user_name="admin"):
    with override_get_user(client=client, user=workflow.user(user_name).user), disable_role_check(client):
        return client.post(
            name="bff_admin_delete_workflow_instance",
            json={"workflow_instance_id": str(workflow.workflow_instance_id)},
        )


def _instance_exists(db, workflow) -> bool:
    db.commit()
    instance = db.execute(select(WorkflowInstance.id).where(WorkflowInstance.id == workflow.workflow_instance_id)).scalar_one_or_none()
    task = db.execute(select(WorkflowInstanceTask.id).where(WorkflowInstanceTask.workflow_instance_id == workflow.workflow_instance_id)).first()
    assert (instance is None) == (task is None)
    return instance is not None


def test_delete_running_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "admin": ["wf-admin"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _delete(client=client, workflow=workflow)

        assert status == 200
        assert not _instance_exists(db, workflow)
        assert _tasks_of(client=client, workflow=workflow) == []


def test_delete_completed_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        status, _ = _delete(client=client, workflow=workflow)

        assert status == 200
        assert not _instance_exists(db, workflow)


def test_delete_workflow_is_refused_for_workflow_owner(db_engine_ctx, monkeypatch):
    monkeypatch.setattr(
        service_application.service_workflow,
        "get_wf_owner_role_to_workflow_mapping",
        lambda: {"wf-owner-bff": [WF_NAME]},
    )
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"], "owner": ["wf-user", "wf-owner-bff"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _delete(client=client, workflow=workflow, user_name="owner")

        assert status == 403
        assert _instance_exists(db, workflow)


def test_delete_workflow_is_refused_for_user(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"initiator": ["wf-user"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        client = Client()

        status, _ = _delete(client=client, workflow=workflow, user_name="initiator")

        assert status == 403
        assert _instance_exists(db, workflow)


def test_admin_assign(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "admin": ["wf-admin"],
                "initiator": ["wf-user"],
                "reviewer": ["wf-user"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        task = workflow.user("initiator").get_usertasks(workflow.workflow_instance_id, 1)
        workflow.user("initiator").assign_task(task_id=task[0].id)

        client = Client()
        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_unassign_task",
                json={"task_id": str(task[0].id)},
                cls=GetSingleTaskResponse,
            )

        assert json_resp.task.assigned_user is None

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_assign_task",
                json={
                    "task_id": str(task[0].id),
                    "user_id": str(workflow.user("initiator").user.id),
                },
                cls=GetSingleTaskResponse,
            )

        assert json_resp.task.assigned_user is not None
        assert str(json_resp.task.assigned_user.id) == str(workflow.user("initiator").user.id)


def test_admin_user_listing_and_delegations(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "admin": ["wf-admin"],
                "principal": ["wf-user"],
                "delegate": ["wf-user"],
            },
        )

        admin = dummy.user("admin").user
        principal = dummy.user("principal").user
        delegate = dummy.user("delegate").user

        table_params = bff_admin.AdminWorkflowUsersBffTableQuerySchema.parse_obj({})
        users = service_application.bff_admin_get_all_users(
            db=db,
            user_id=admin.id,
            read_page=tables.offset_page(table_params),
        )
        assert any(u["id"] == principal.id for u in users.ITEMS)

        detail = service_application.admin_get_user_detail(
            db=db,
            admin_user_id=admin.id,
            target_user_id=principal.id,
        )
        assert detail["user"]["id"] == principal.id

        updated_detail = service_application.admin_set_user_delegations(
            db=db,
            admin_user_id=admin.id,
            principal_user_id=principal.id,
            delegations=[(delegate.id, dt_now_naive() + timedelta(days=1))],
        )

        assert any(d["delegate"]["id"] == delegate.id for d in updated_detail["delegations"])

        filtered_params = bff_admin.AdminWorkflowUsersBffTableQuerySchema.parse_obj(
            {"f_roles": "wf-admin"},
        )
        filtered_users = service_application.bff_admin_get_all_users(
            db=db,
            user_id=admin.id,
            read_page=tables.offset_page(filtered_params),
        )
        assert any(u["id"] == admin.id for u in filtered_users.ITEMS)
        assert all("wf-admin" in u["roles"] for u in filtered_users.ITEMS)


# ---------------------------------------------------------------------------
# new endpoint-level tests
# ---------------------------------------------------------------------------


def test_admin_get_statistic_information(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, _ = client.post(
                name="bff_admin_get_statistics_information",
                json={},
                cls=ReducedWorkflowInstanceResponse,
            )

        assert status == 200


def test_admin_statistics_graph_shows_current_title(db_engine_ctx):
    """Instances are labelled with the current workflow title, not the stored one.
    A workflow without definition keeps its newest stored title."""
    with db_engine_ctx():
        db = SessionLocal()
        renamed = _create_completed_workflow(db=db)
        removed_old = _create_completed_workflow(db=db)
        removed_new = _create_completed_workflow(db=db)

        db.get(WorkflowInstance, renamed.workflow_instance_id).title = "Old title"
        for workflow, title, age in ((removed_old, "First title", timedelta(days=2)), (removed_new, "Second title", timedelta(days=1))):
            instance = db.get(WorkflowInstance, workflow.workflow_instance_id)
            instance.name = "RemovedFlow"
            instance.title = title
            instance.created_at = dt_now_naive() - age
        db.commit()

        client = Client()
        with override_get_user(client=client, user=renamed.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_statistics_information",
                json={},
                cls=ReducedWorkflowInstanceResponse,
            )

        titles = {item.id: item.title for item in json_resp.ITEMS}
        assert titles[renamed.workflow_instance_id] == "Test Flow BFF"
        assert titles[removed_old.workflow_instance_id] == "Second title"
        assert titles[removed_new.workflow_instance_id] == "Second title"


def test_admin_statistics_graph_only_shows_administered_workflows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        items = {}
        for name in ("initiator", "admin"):
            with override_get_user(client=client, user=workflow.user(name).user), disable_role_check(client):
                _, json_resp = client.post(
                    name="bff_admin_get_statistics_information",
                    json={},
                    cls=ReducedWorkflowInstanceResponse,
                )
            items[name] = [item.id for item in json_resp.ITEMS]

        assert items["initiator"] == []
        assert items["admin"] == [workflow.workflow_instance_id]


def test_admin_get_all_users_endpoint(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "admin": ["wf-admin"],
                "alice": ["wf-user"],
                "bob": ["wf-user"],
            },
        )
        client = Client()

        with override_get_user(client=client, user=dummy.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_all_users",
                json={},
                cls=GetAllUsersResponse,
            )

        assert status == 200
        ids = {u.id for u in json_resp.ITEMS}
        assert dummy.user("alice").user.id in ids
        assert dummy.user("bob").user.id in ids


def test_admin_get_user_detail(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "admin": ["wf-admin"],
                "principal": ["wf-user"],
            },
        )
        client = Client()

        with override_get_user(client=client, user=dummy.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_get_user_detail",
                json={"user_id": str(dummy.user("principal").user.id)},
                cls=GetUserDetailResponse,
            )

        assert status == 200
        assert json_resp.user.id == dummy.user("principal").user.id


def test_admin_set_user_delegations_endpoint(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "admin": ["wf-admin"],
                "principal": ["wf-user"],
                "delegate": ["wf-user"],
            },
        )
        client = Client()

        valid_until = (dt_now_naive() + timedelta(days=1)).isoformat()
        with override_get_user(client=client, user=dummy.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_set_user_delegations",
                json={
                    "user_id": str(dummy.user("principal").user.id),
                    "delegations": [
                        {
                            "delegate_user_id": str(dummy.user("delegate").user.id),
                            "valid_until": valid_until,
                        },
                    ],
                },
                cls=GetUserDetailResponse,
            )

        assert status == 200
        assert any(d.delegate.id == dummy.user("delegate").user.id for d in json_resp.delegations)


def test_admin_replace_task_data(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        task = workflow.user("initiator").get_usertasks(workflow.workflow_instance_id, 1)[0]

        client = Client()
        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_replace_task_data",
                json={"task_id": str(task.id), "data": {"required_text": "replaced", "short_code": "xy"}},
                cls=GetSingleTaskResponse,
            )

        assert status == 200
        assert json_resp.task.data == {"required_text": "replaced", "short_code": "xy"}


def test_admin_download_attachment(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        workflow.user("initiator").submit(
            task_data={**FORM1_DATA_MIN, "attachment": _png_attachment()},
            workflow_instance_id=workflow.workflow_instance_id,
        )

        attachments = service_application.find_all_workflow_attachments(
            db=db, workflow_instance_id=workflow.workflow_instance_id,
        )
        assert attachments, "expected at least one attachment after upload"
        tasks = service_application.get_usertasks_for_user_id(
            db=db, user_id=workflow.user("initiator").user.id,
            workflow_instance_id=workflow.workflow_instance_id, state="completed",
        )
        task_id = tasks[0].id

        client = Client()
        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            url = client.root_client.app.url_path_for("bff_admin_download_attachment")
            response = client.root_client.post(
                url, json={"task_id": str(task_id), "hash": attachments[0].hash},
            )

        assert response.status_code == 200
        assert "content-disposition" in {k.lower() for k in response.headers}

        # A user who does not administer the workflow must not get the file.
        with override_get_user(client=client, user=workflow.user("initiator").user), disable_role_check(client):
            response = client.root_client.post(
                url, json={"task_id": str(task_id), "hash": attachments[0].hash},
            )

        assert response.status_code == 403


def test_admin_search_wf_users(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(
            db_session=db,
            users_with_roles={"admin": ["wf-admin"], "searched": ["wf-user"]},
        )
        client = Client()

        with override_get_user(client=client, user=dummy.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_search_wf_users",
                json={"search": "searched"},
                cls=SearchUsersResponse,
            )

        assert status == 200
        assert any(o.value == dummy.user("searched").user.id for o in json_resp.options)


def test_admin_unassign_task(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        task = workflow.user("initiator").get_usertasks(workflow.workflow_instance_id, 1)[0]
        workflow.user("initiator").assign_task(task_id=task.id)

        client = Client()
        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, json_resp = client.post(
                name="bff_admin_unassign_task",
                json={"task_id": str(task.id)},
                cls=GetSingleTaskResponse,
            )

        assert status == 200
        assert json_resp.task.assigned_user is None


def test_admin_system_information(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        dummy = WorkflowDummy(db_session=db, users_with_roles={"admin": ["wf-admin"]})

        client = Client()
        with override_get_user(client=client, user=dummy.user("admin").user), disable_role_check(client):
            status, json_resp = client.get(name="bff_admin_system_information", cls=GetSystemInformationResponse)

        assert status == 200
        assert json_resp.build_number  # default "dev" in tests


def test_admin_get_all_tasks_filters_erroneous_of_running_instances(db_engine_ctx):
    """The filter combination for the admin view "erroneous tasks of running workflows":
    f_state_error=True + f_workflow_instance___is_completed=False must exclude
    erroneous tasks whose instance is already completed."""
    with db_engine_ctx():
        db = SessionLocal()

        completed = _create_completed_workflow(db=db)
        completed_task = db.execute(
            select(WorkflowInstanceTask).where(
                WorkflowInstanceTask.workflow_instance_id == completed.workflow_instance_id,
            ),
        ).scalars().first()
        completed_task.state_error = True
        db.commit()

        running = WorkflowDummy(
            db_session=db,
            users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        running.user("initiator").submit(
            task_data=FORM1_DATA_TRIGGER_ERROR,
            workflow_instance_id=running.workflow_instance_id,
        )

        params = bff_admin.AdminWorkflowInstanceTasksBffTableQuerySchema(
            f_state_error=True,
            f_workflow_instance___is_completed=False,
        )
        result = service_application.bff_admin_get_all_tasks(
            db=db,
            user_id=running.user("admin").user.id,
            read_page=tables.offset_page(params),
        )

        assert result.COUNT > 0
        assert all(t.state_error for t in result.ITEMS)
        assert all(not t.workflow_instance.is_completed for t in result.ITEMS)
        returned_instance_ids = {t.workflow_instance.id for t in result.ITEMS}
        assert running.workflow_instance_id in returned_instance_ids
        assert completed.workflow_instance_id not in returned_instance_ids


def test_admin_get_task_states_per_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _create_completed_workflow(db=db)
        client = Client()

        with override_get_user(client=client, user=workflow.user("admin").user), disable_role_check(client):
            status, _ = client.get(
                name="bff_admin_get_task_states_per_workflow",
                params={"wf_name": WF_NAME},
                cls=WorkflowStateResponse,
            )

        assert status == 200
