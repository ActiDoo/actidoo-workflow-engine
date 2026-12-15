# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Read-only forms of completed user tasks on a page, and their files."""

import base64
import json
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.fastapi import app
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.models import WorkflowInstanceTask
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import Selection, course, register_page
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from actidoo_wfe.wf.types import TaskFormReference

WORKFLOW = "TestFlowDemoFormUpload"
NOTE = {"datauri": f"data:text/plain;name=note.txt;base64,{base64.b64encode(b'content of note.txt').decode()}"}
REPORT = {"datauri": f"data:application/pdf;name=report.pdf;base64,{base64.b64encode(b'content of report.pdf').decode()}"}
UPLOADS = {"file_single": NOTE, "file_multi_accept_required": [REPORT]}
NOT_FOUND = (404, {"detail": "Not found"})


@pytest.fixture(autouse=True)
def _registrations(isolated_page_registry, isolated_data_source_registry, isolated_catalogs, mock_send_text_mail):
    """Two sources over the instances a user started. Only ``with_forms`` grants task data."""

    def started_by_the_user(src, user):
        view = src.workflow_instances
        return select(view.c.id, view.c.title).where(view.c.created_by_id == user.id)

    for name, task_data in (("with_forms", True), ("without_forms", False)):
        register_data_source(name=name, workflows=[WORKFLOW], key="id", instance_key="id", task_data=task_data, fields=[FieldDef("title")])(started_by_the_user)

    @register_page(name="uploads", roles=["sales"], sources=["with_forms", "without_forms"])
    def uploads(page):
        selected = page.table("instances", source="with_forms", selectable=True)
        course(page, selected)
        # The same instance, read through the source that grants no task data.
        course(page, selected and replace(selected, source="without_forms"))
        page.task_form(selected, task=page.select("task", label="Task", options=_task_options(selected)), title="Submitted")

    @register_page(name="plain", roles=["sales"], sources=["without_forms"])
    def plain(page):
        pass


def _task_options(selection) -> list[str]:
    """Every task of the selected instance, so that a test can ask for the form of any of them."""
    if selection is None:
        return [""]
    task = WorkflowInstanceTask
    return [""] + [str(task_id) for task_id in SessionLocal().scalars(select(task.id).where(task.workflow_instance_id == selection.instance_id))]


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "sales"], "ben": ["wf-user", "sales"], "carl": ["wf-user"]})


def _upload(db, users: WorkflowDummy, user: str, submit=True) -> uuid.UUID:
    """An instance of the upload workflow; with ``submit`` its first form is completed."""
    instance_id = service_application.start_workflow(db=db, name=WORKFLOW, user_id=users.user(user).user.id)
    db.commit()
    if submit:
        users.user(user).submit(task_data=UPLOADS, workflow_instance_id=instance_id)
    return instance_id


def _task(db, instance_id: uuid.UUID, name: str) -> uuid.UUID:
    task = WorkflowInstanceTask
    return db.scalar(select(task.id).where(task.workflow_instance_id == instance_id, task.name == name))


def _get(users: WorkflowDummy, user: str, route: str, client_version=1, **path):
    client = Client() if client_version else Client(client_version=None)
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        return client.root_client.get(app.url_path_for(route, **path))


def _form(users, user, instance_id, task_id, page="uploads", source="with_forms"):
    return _get(users, user, "pages_get_task_form", page_name=page, source_name=source, instance_id=str(instance_id), task_id=str(task_id))


def _file(users, user, instance_id, task_id, file_hash, **options):
    return _get(users, user, "pages_download_task_attachment", page_name="uploads", source_name="with_forms", instance_id=str(instance_id), task_id=str(task_id), file_hash=file_hash, **options)


# --- Blocks ----------------------------------------------------------------


def test_the_course_links_the_forms_of_completed_user_tasks_where_the_source_grants_them(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _upload(db, users, "anna")

        page = render_page(db, "uploads", users.user("anna").user.id, instances=str(instance_id))

        _, granted, withheld = page.blocks[:3]
        completed, ready = granted.items
        assert (completed.state, ready.state) == ("completed", "ready")
        assert completed.form.model_dump() == {"source": "with_forms", "params": {}, "instance": str(instance_id), "task": str(_task(db, instance_id, "UploadFiles"))}
        # Nothing was submitted in a task that is still open.
        assert ready.form is None
        assert [item.form for item in withheld.items] == [None, None]


def test_a_form_block_appears_only_for_a_completed_user_task_the_source_gives(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _upload(db, users, "anna")
        bens = _upload(db, users, "ben")
        completed, ready = _task(db, annas, "UploadFiles"), _task(db, annas, "ReviewUploads")

        def form_blocks(user, instance, task):
            page = render_page(db, "uploads", users.user(user).user.id, instances=str(instance), task=str(task))
            return [block.model_dump() for block in page.blocks if block.type == "task_form"]

        assert form_blocks("anna", annas, completed) == [
            {"type": "task_form", "title": "Submitted", "form": {"source": "with_forms", "params": {}, "instance": str(annas), "task": str(completed)}},
        ]
        assert form_blocks("anna", annas, ready) == []
        # The completed task of someone else's instance, whichever instance is named with it.
        assert form_blocks("anna", bens, _task(db, bens, "UploadFiles")) == []
        assert form_blocks("anna", annas, _task(db, bens, "UploadFiles")) == []


def test_a_form_block_needs_a_source_that_grants_task_data(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _upload(db, users, "anna")
        task_id = _task(db, instance_id, "UploadFiles")

        @register_page(name="withheld", roles=["sales"], sources=["without_forms"])
        def withheld(page):
            page.task_form(Selection(source="without_forms", params={}, key=str(instance_id), instance_id=instance_id), task=str(task_id))
            page.task_form(None, task=None)

        assert render_page(db, "withheld", users.user("anna").user.id).blocks == []


def test_the_course_the_submitted_forms_and_a_form_block_offer_the_same_forms(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _upload(db, users, "anna")
        completed, ready = _task(db, instance_id, "UploadFiles"), _task(db, instance_id, "ReviewUploads")

        @register_page(name="three_views", roles=["sales"], sources=["with_forms", "without_forms"])
        def three_views(page):
            selected = page.table("instances", source=page.tabs("source", options=["with_forms", "without_forms"]), selectable=True)
            course(page, selected)
            page.submitted_forms(selected)
            page.task_form(selected, task=completed)
            page.task_form(selected, task=ready)

        def forms(source):
            page = render_page(db, "three_views", users.user("anna").user.id, source=source, instances=str(instance_id))
            _, _, timeline, *blocks = page.blocks
            return [item.form for item in timeline.items], [block.form for block in blocks]

        submitted = TaskFormReference(source="with_forms", params={}, instance=str(instance_id), task=str(completed))
        # The open task offers no form in any of the three; the completed one the same in each.
        assert forms("with_forms") == ([submitted, None], [submitted, submitted])
        assert forms("without_forms") == ([None, None], [])


# --- BFF -------------------------------------------------------------------


def test_the_bff_serves_the_form_as_it_was_submitted(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _upload(db, users, "anna")
        task_id = _task(db, instance_id, "UploadFiles")

        response = _form(users, "anna", instance_id, task_id)

        assert response.status_code == 200
        form = response.json()
        assert (form["task_id"], form["title"]) == (str(task_id), "Upload Files")
        assert form["data"]["file_single"]["filename"] == "note.txt"
        assert form["uischema"]["file_single"]["ui:disabled"] is True
        assert "file_single" in form["jsonschema"]["properties"]


def test_a_form_is_not_found_unless_page_source_instance_and_task_all_allow_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _upload(db, users, "anna")
        bens = _upload(db, users, "ben")
        completed, ready = _task(db, annas, "UploadFiles"), _task(db, annas, "ReviewUploads")

        answers = [
            # carl has no role of the page; ben does not get anna's instance.
            _form(users, "carl", annas, completed),
            _form(users, "ben", annas, completed),
            # The source grants no task data; the page does not name the source; no such page.
            _form(users, "anna", annas, completed, source="without_forms"),
            _form(users, "anna", annas, completed, page="plain"),
            _form(users, "anna", annas, completed, page="missing"),
            # A task that is still open; a task of another instance; no such task or instance.
            _form(users, "anna", annas, ready),
            _form(users, "anna", annas, _task(db, bens, "UploadFiles")),
            _form(users, "anna", annas, uuid.uuid4()),
            _form(users, "anna", uuid.uuid4(), completed),
        ]

        assert [(answer.status_code, answer.json()) for answer in answers] == [NOT_FOUND] * len(answers)
        assert _form(users, "anna", annas, completed).status_code == 200


def test_the_bff_serves_the_files_the_form_shows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _upload(db, users, "anna")
        bens = _upload(db, users, "ben")
        task_id = _task(db, annas, "UploadFiles")
        note = _form(users, "anna", annas, task_id).json()["data"]["file_single"]

        # A download is opened by the browser itself and carries no client version.
        download = _file(users, "anna", annas, task_id, note["hash"], client_version=None)

        assert download.status_code == 200
        assert download.content == b"content of note.txt"
        assert download.headers["content-type"].startswith("text/plain")
        assert "note.txt" in download.headers["content-disposition"]

        answers = [
            _file(users, "anna", annas, task_id, "0" * 64),
            _file(users, "ben", annas, task_id, note["hash"]),
            _file(users, "carl", annas, task_id, note["hash"]),
            # The same file content in another instance is that instance's file.
            _file(users, "anna", bens, _task(db, bens, "UploadFiles"), note["hash"]),
            _file(users, "anna", annas, _task(db, annas, "ReviewUploads"), note["hash"]),
        ]
        assert [(answer.status_code, answer.json()) for answer in answers] == [NOT_FOUND] * len(answers)


def test_the_form_needs_the_client_version_and_wellformed_parameters(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _upload(db, users, "anna")
        task_id = _task(db, instance_id, "UploadFiles")
        path = app.url_path_for("pages_get_task_form", page_name="uploads", source_name="with_forms", instance_id=str(instance_id), task_id=str(task_id))

        assert _get(users, "anna", "pages_get_task_form", client_version=None, page_name="uploads", source_name="with_forms", instance_id=str(instance_id), task_id=str(task_id)).status_code == 426

        client = Client()
        with override_get_user(client=client, user=users.user("anna").user), disable_role_check(client):
            assert client.root_client.get(path, params={"params": json.dumps({})}).status_code == 200
            assert client.root_client.get(path, params={"params": "[1]"}).status_code == 422
            # The source takes no parameters, so it refuses one.
            assert client.root_client.get(path, params={"params": json.dumps({"status": "x"})}).status_code == 422
