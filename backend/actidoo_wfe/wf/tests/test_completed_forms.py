# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import base64
import uuid

from sqlalchemy import select, update

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf import service_form
from actidoo_wfe.wf.models import WorkflowInstanceTask
from actidoo_wfe.wf.service_form import get_completed_form, get_form_file
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _file(name: str, mimetype: str) -> dict:
    content = base64.b64encode(f"content of {name}".encode()).decode()
    return {"datauri": f"data:{mimetype};name={name};base64,{content}"}


TXT = _file("note.txt", "text/plain")
PNG = _file("image.png", "image/png")
PDF = _file("report.pdf", "application/pdf")
UPLOADS = {"file_single": TXT, "file_multi": [PNG], "file_multi_accept_required": [PDF]}


def _start(db, workflow_name="TestFlowBff") -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"initiator": ["wf-user"]}, workflow_name=workflow_name, start_user="initiator")


def _task(db, workflow: WorkflowDummy, name: str) -> WorkflowInstanceTask:
    task = WorkflowInstanceTask
    return db.execute(select(task).where(task.workflow_instance_id == workflow.workflow_instance_id, task.name == name)).scalar_one()


def _form(db, workflow: WorkflowDummy, task_name: str, locale="en-US"):
    return get_completed_form(db, workflow.workflow_instance_id, _task(db, workflow, task_name).id, locale)


def _disabled(uischema: dict) -> dict:
    return {key: node.get("ui:disabled") for key, node in uischema.items() if isinstance(node, dict) and "ui:path" in node}


def test_a_completed_user_task_gives_its_form_with_what_was_submitted(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        workflow.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)

        form = _form(db, workflow, "Form1")

        assert (form.task_id, form.title) == (_task(db, workflow, "Form1").id, "Form 1")
        assert form.data["required_text"] == "valid text"
        assert set(form.jsonschema["properties"]) >= {"required_text", "short_code"}
        disabled = _disabled(form.uischema)
        assert disabled and all(disabled.values())


def test_only_a_completed_user_task_of_that_instance_has_a_form(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        other = _start(db)
        other.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=other.workflow_instance_id)
        workflow.user("initiator").submit(task_data={**FORM1_DATA, "trigger_error": True}, workflow_instance_id=workflow.workflow_instance_id)
        completed_elsewhere = _task(db, other, "Form1").id

        # Open, of another instance, a technical step, unknown.
        assert _form(db, other, "Form2") is None
        assert get_completed_form(db, workflow.workflow_instance_id, completed_elsewhere, "en-US") is None
        assert _form(db, workflow, "CrashTask") is None
        assert get_completed_form(db, workflow.workflow_instance_id, uuid.uuid4(), "en-US") is None
        assert _form(db, workflow, "Form1") is not None


def test_a_completed_select_shows_the_label_or_the_stored_value(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlow_SelectMultiple")
        task_name = workflow.user("initiator").get_usertasks(workflow.workflow_instance_id, 1)[0].name
        workflow.user("initiator").submit(
            task_data={
                "select_static_required": "value1",
                "select_dynamic_required": "option01",
                "select_dynamic": "option02",
                "select_dynamic_multiple": ["option03", "option01"],
            },
            workflow_instance_id=workflow.workflow_instance_id,
        )

        form = _form(db, workflow, task_name)

        properties = form.jsonschema["properties"]
        assert form.uischema["select_dynamic"]["ui:widget"] == "SelectStatic"
        assert properties["select_dynamic"]["oneOf"] == [{"const": "option02", "title": "Option Zwei"}]
        assert form.uischema["select_dynamic_multiple"]["ui:widget"] == "MultiSelectStatic"
        assert properties["select_dynamic_multiple"]["items"]["oneOf"] == [{"const": "option03", "title": "Option 3"}, {"const": "option01", "title": "Option Eins"}]

        def unavailable(**kwargs):
            raise TimeoutError("Options unavailable")

        monkeypatch.setattr(service_form, "get_file_options", unavailable)
        archived = _form(db, workflow, task_name)
        assert archived.data["select_dynamic"] == "option02"
        assert archived.jsonschema["properties"]["select_dynamic"]["oneOf"] == [{"const": "option02", "title": "option02"}]


def test_the_form_follows_the_locale(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlow_Translation")
        task_name = workflow.user("initiator").get_usertasks(workflow.workflow_instance_id, 1)[0].name
        workflow.user("initiator").assign_submit(workflow_instance_id=workflow.workflow_instance_id, task_data={"textfield1": "x", "select1": "value1"})

        german, english = _form(db, workflow, task_name, "de-DE"), _form(db, workflow, task_name, "en-US")

        assert (german.title, english.title) == ("Die erste Aufgabe", "The first task")
        assert german.jsonschema["properties"]["textfield1"]["title"] == "Erste Eingabe"
        assert english.jsonschema["properties"]["textfield1"]["title"] != "Erste Eingabe"
        # The labels of a static select are translated as well.
        assert {"const": "value1", "title": "Erster Wert"} in german.jsonschema["properties"]["select1"]["oneOf"]


def test_the_files_of_a_completed_form_can_be_fetched(db_engine_ctx, mock_send_text_mail):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlowDemoFormUpload")
        other = _start(db, "TestFlowDemoFormUpload")
        workflow.user("initiator").submit(task_data=UPLOADS, workflow_instance_id=workflow.workflow_instance_id)
        task_id = _task(db, workflow, "UploadFiles").id

        form = get_completed_form(db, workflow.workflow_instance_id, task_id, "en-US")
        note = form.data["file_single"]
        assert (note["filename"], "datauri" in note) == ("note.txt", False)

        file = get_form_file(db, workflow.workflow_instance_id, task_id, note["hash"])
        assert (file.filename, file.mimetype, file.data) == ("note.txt", "text/plain", b"content of note.txt")
        image = get_form_file(db, workflow.workflow_instance_id, task_id, form.data["file_multi"][0]["hash"])
        assert (image.filename, image.data) == ("image.png", b"content of image.png")

        # A hash the form does not show, and a form that is not completed.
        assert get_form_file(db, workflow.workflow_instance_id, task_id, "0" * 64) is None
        assert get_form_file(db, other.workflow_instance_id, _task(db, other, "UploadFiles").id, note["hash"]) is None
        assert get_form_file(db, other.workflow_instance_id, task_id, note["hash"]) is None


def test_what_a_hidden_field_holds_is_neither_shown_nor_fetched(db_engine_ctx, mock_send_text_mail):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db, "TestFlowDemoFormUpload")
        workflow.user("initiator").submit(task_data=UPLOADS, workflow_instance_id=workflow.workflow_instance_id)
        task = _task(db, workflow, "UploadFiles")
        # As stored by an engine that kept the value of a hidden field: the note sits in
        # ``file_required``, which the form hides unless ``show_required`` is ticked.
        stored = dict(task.data)
        note = stored.pop("file_single")
        db.execute(update(WorkflowInstanceTask).where(WorkflowInstanceTask.id == task.id).values(data={**stored, "file_required": note}))
        db.commit()

        form = get_completed_form(db, workflow.workflow_instance_id, task.id, "en-US")

        assert "file_required" not in form.data
        assert get_form_file(db, workflow.workflow_instance_id, task.id, note["hash"]) is None
        assert get_form_file(db, workflow.workflow_instance_id, task.id, form.data["file_multi"][0]["hash"]) is not None
