# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The form of a completed user task, as it was submitted, for reading only.

Built from what the task row stores: the form schemas and the submitted data.
The workflow instance itself is not restored.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from actidoo_wfe.storage import FileContent, get_file_content
from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf import repository, service_form, service_i18n, service_workflow
from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask
from actidoo_wfe.wf.types import ReactJsonSchemaFormData

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CompletedForm:
    """The form of a completed user task with what was submitted, for reading only."""

    task_id: uuid.UUID
    title: str
    jsonschema: dict
    uischema: dict
    data: dict


def get_completed_form(db: Session, workflow_instance_id: uuid.UUID, task_id: uuid.UUID, locale: str | None) -> CompletedForm | None:
    """The form of a completed user task of the instance, with what was submitted.

    The data goes through the same cleaning as a submission, so values of hidden
    fields are not shown. ``None`` if there is no such task or its form cannot be
    prepared.
    """
    task = WorkflowInstanceTask
    found = db.execute(
        select(task.title, task.name, task.jsonschema, task.uischema, task.data, WorkflowInstance.name.label("workflow_name"))
        .join(WorkflowInstance, WorkflowInstance.id == task.workflow_instance_id)
        .where(task.id == task_id, task.workflow_instance_id == workflow_instance_id, task.manual, task.state_completed),
    ).first()
    if found is None or not found.jsonschema or not found.uischema:
        return None

    workflow_name = found.workflow_name
    try:
        form = service_i18n.translate_form_data(
            form_data=ReactJsonSchemaFormData(jsonschema=found.jsonschema, uischema=found.uischema),
            workflow_name=workflow_name,
            locale=locale,
        )
        options_folder = workflow_providers.get_workflow_directory(workflow_name) / "options"
        functions_env = service_workflow.get_workflow_functions_env(workflow_name)
        data = service_form.validate_task_data(
            form=form,
            task_data=found.data if isinstance(found.data, dict) else {},
            options_folder=options_folder,
            functions_env=functions_env,
            log_validation_errors=False,
            locale=locale,
        ).task_data

        def resolve_options(path: list[str]) -> list[tuple[Any, str]]:
            # Looking up a label may reach an external system. The stored value stands in if that fails.
            try:
                return service_form.get_options(jsonschema=form.jsonschema, property_path=path, options_folder=options_folder, form_data=data, functions_env=functions_env)
            except Exception:
                log.warning("Options of %s in task %s could not be loaded", path, task_id, exc_info=True)
                return []

        uischema, jsonschema = service_form.make_uischema_read_only(form.uischema, jsonschema=form.jsonschema, resolve_options=resolve_options, form_data=data)
    except Exception:
        log.exception("The completed form of task %s cannot be shown", task_id)
        return None

    title = service_i18n.translate_string(msgid=found.title, workflow_name=workflow_name, locale=locale) if found.title else found.name
    return CompletedForm(task_id=task_id, title=title, jsonschema=jsonschema, uischema=uischema, data=data)


def _file_names(data: Any, file_hash: str) -> list[str]:
    """The names under which the form data holds a file with this hash."""
    if isinstance(data, dict):
        if data.get("hash") == file_hash and isinstance(data.get("filename"), str):
            return [data["filename"]]
        return [name for value in data.values() for name in _file_names(value, file_hash)]
    if isinstance(data, list):
        return [name for value in data for name in _file_names(value, file_hash)]
    return []


def get_form_file(db: Session, workflow_instance_id: uuid.UUID, task_id: uuid.UUID, file_hash: str) -> FileContent | None:
    """A file of a completed form. Only what the form shows can be fetched."""
    form = get_completed_form(db, workflow_instance_id, task_id, None)
    if form is None:
        return None
    names = _file_names(form.data, file_hash)
    if not names:
        return None
    stored = next(
        (link.attachment for link in repository.find_task_attachments_by_worfklow_instance_id(db=db, workflow_instance_id=workflow_instance_id) if link.attachment.hash == file_hash),
        None,
    )
    if stored is None or not stored.file:
        return None
    return FileContent(filename=names[0], mimetype=stored.mimetype, data=get_file_content(stored.file.file_id))
