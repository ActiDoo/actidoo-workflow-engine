# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Application services used by workflow APIs."""

from __future__ import annotations

import datetime
import hashlib
import logging
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from typing import Any, Literal, NamedTuple

from sqlalchemy import Engine, select, text
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from actidoo_wfe.helpers.bff_table import BffTableQuerySchemaBase, PaginatedData
from actidoo_wfe.helpers.datauri import DataURI
from actidoo_wfe.helpers.schema import CursorPaginatedDataSchema, PaginatedDataSchema
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.i18n import translate_label
from actidoo_wfe.settings import settings
from actidoo_wfe.storage import FileContent, get_file_content
from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf import repository, repository_projection, service_data_sources, service_form, service_i18n, service_projections, service_user, service_workflow, views
from actidoo_wfe.wf.constants import TEMPLATE_MODE_UISCHEMA_KEY, RetryOutcome, TemplateMode
from actidoo_wfe.wf.exceptions import (
    AttachmentNotFoundException,
    FormTemplatesDisabledException,
    FormTemplatesNotAvailableException,
    InvalidWorkflowSpecException,
    PageNotFoundError,
    TaskAlreadyAssignedToDifferentUserException,
    TaskCannotBeUnassignedException,
    TaskIsNotInReadyUsertasksException,
    TaskNotAccessibleException,
    TemplateNotFoundException,
    UserMayNotAdministrateThisWorkflowException,
    UserMayNotAdministrateUsersException,
    UserMayNotCopyWorkflowException,
    UserMayNotStartWorkflowException,
    ValidationResultContainsErrors,
    WorkflowCopySourceNotFoundException,
    WorkflowDefinitionMissingError,
    WorkflowInstanceAlreadyFinishedException,
    WorkflowSpecNotFoundException,
)
from actidoo_wfe.wf.models import (
    WorkflowInstanceTaskAttachment,
    WorkflowMessage,
    WorkflowUserFormTemplate,
)
from actidoo_wfe.wf.registry_data_model import create_registered_data_model_tables
from actidoo_wfe.wf.repository import (
    store_attachment,
    store_attachment_for_task,
    store_attachment_for_workflow_instance,
)
from actidoo_wfe.wf.service_data_sources import data_source_registry
from actidoo_wfe.wf.service_form import (
    get_attachments,
    iterate_and_replace_datauri,
    make_uischema_read_only,
    set_nested_error,
)
from actidoo_wfe.wf.service_pages import Area, AreaEntry, Page, PageDescriptor, area_registry, page_registry, validate_pages
from actidoo_wfe.wf.types import (
    AggregateResponse,
    AreaEntryResponse,
    AreaResponse,
    Attachment,
    FormTemplateResult,
    NumberRangeSummary,
    PageResponse,
    ProjectionStatus,
    ReactJsonSchemaFormData,
    RecordsResponse,
    ReducedWorkflowInstanceResponse,
    TaskFormResponse,
    UploadedAttachmentRepresentation,
    UserRepresentation,
    UserTaskRepresentation,
    UserTaskWithoutNestedAssignedUserRepresentation,
    VersionChainResponse,
    WorkflowInstanceRepresentation,
    WorkflowInstanceWithoutTasksRepresentation,
    WorkflowPreviewRepresentation,
    WorkflowRepresentation,
    WorkflowSpecRepresentation,
    WorkflowStateResponse,
    WorkflowStatisticsRepresentation,
)

log = logging.getLogger(__name__)


def initialize_workflow_extensions(engine: Engine) -> None:
    """Validate all declarations after extension discovery and schedule new projection revisions."""
    for kind, errors in (
        ("data sources", data_source_registry.validate(workflow_exists=service_workflow.can_load_workflow)),
        ("projections", service_projections.projection_registry.validate(workflow_exists=service_workflow.can_load_workflow)),
        ("pages", validate_pages()),
    ):
        if errors:
            raise ValueError(f"Invalid {kind}:\n  " + "\n  ".join(errors))
    for warning in area_registry.disagreements():
        log.warning("Menu: %s", warning)

    # Day buckets need MySQL's named time zone tables.
    if settings.time_zone != "UTC":
        with engine.connect() as connection:
            if connection.scalar(text("SELECT CONVERT_TZ('2000-01-01 00:00:00', '+00:00', :zone)"), {"zone": settings.time_zone}) is None:
                raise ValueError(f"TIME_ZONE '{settings.time_zone}' is unknown to the database: load its time zone tables.")

    # Bundled demo tables have no extension migration.
    if settings.show_test_workflows:
        create_registered_data_model_tables(engine)
        service_projections.create_registered_projection_tables(engine)
    with Session(engine) as db:
        service_projections.sync_projections(db)


def _resolve_workflow_start(db: Session, name: str | None, user_id: uuid.UUID, copy_from: uuid.UUID | None):
    source = None
    if copy_from is not None:
        try:
            source = repository.load_workflow_instance(db=db, workflow_id=copy_from)
        except NoResultFound as error:
            raise WorkflowCopySourceNotFoundException() from error
        if service_workflow.get_created_by_id(source) != user_id:
            raise UserMayNotCopyWorkflowException()
        name = source.spec.name

    assert name is not None
    user = repository.load_user(db=db, user_id=user_id)
    repository.persist_workflow_spec(db=db, name=name)
    if not service_workflow.can_load_workflow(name=name):
        raise InvalidWorkflowSpecException()
    if not service_workflow.user_may_start_workflow(name=name, user=user):
        raise UserMayNotStartWorkflowException()
    return name, user, source


def start_workflow(
    db: Session,
    name: str | None,
    user_id: uuid.UUID,
    initial_task_data: dict | None = None,
    trusted_seed: bool = False,
    copy_from: uuid.UUID | None = None,
) -> uuid.UUID:
    """Starts a workflow with the given name, and the given user as creator. Returns the workflow ID.

    ``trusted_seed`` marks ``initial_task_data`` as a server-built engine seed: it is
    applied to the first user task as-is (technical fields kept, no form validation).
    Only pass ``True`` for server-built data — never for client-supplied form data,
    which must go through form validation.

    ``copy_from`` starts a copy of that instance: workflow and first-task data come
    from it. Values that break today's form still land in the task; its submit checks them.
    """
    name, user_rep, source = _resolve_workflow_start(db, name, user_id, copy_from)
    workflow = service_workflow.start_process(name=name, created_by=user_rep)

    # A trusted seed is the workflow's engine start data: seed it into the root task
    # BEFORE run_workflow, so service tasks that run before the first user task already
    # see it in task_data (Spiff propagates parent->child). Untrusted client start-form
    # data (trusted_seed=False) is NOT seeded here; it stays scoped to the first user
    # task and is cleaned against that task's form below.
    if initial_task_data is not None and trusted_seed:
        workflow.task_tree.set_data(**deepcopy(initial_task_data))

    service_workflow.run_workflow(workflow=workflow)

    copied_task_attachments: list[tuple[uuid.UUID, list[UploadedAttachmentRepresentation]]] = []

    if initial_task_data is not None or source is not None:
        ready_tasks_in_new_workflow = service_workflow.get_usertasks_for_user(
            workflow=workflow,
            user=user_rep,
            state="ready",
        )

        if source is not None:
            initial_task_data = _first_task_copy_data(source, user_rep, ready_tasks_in_new_workflow)
        if not ready_tasks_in_new_workflow:
            log.warning("No ready user tasks available to apply initial data for workflow %s", name)
        else:
            first_task = ready_tasks_in_new_workflow[0]
            if trusted_seed:
                # A trusted, server-built seed is not a form submission: it was already
                # seeded into the task tree before run_workflow (and enriched by the
                # service tasks that run before the first user task), so it is applied
                # as-is. It must not go through form validation — a prefill may legitimately
                # leave required fields empty for the user to fill in the form.
                first_task_data = first_task.data
            else:
                first_task_data = _clean_submitted_task_data(
                    workflow=workflow,
                    task=first_task,
                    submitted_data=initial_task_data,
                    locale=user_rep.locale,
                    raise_on_errors=copy_from is None,
                )
                service_workflow.update_task_data(
                    workflow=workflow,
                    task_id=first_task.id,
                    cleaned_task_data=first_task_data,
                )
            attachments = get_attachments(first_task_data)
            if attachments:
                copied_task_attachments.append((first_task.id, attachments))

    repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_id)
    _persist_copied_attachments(
        db=db,
        workflow_instance_id=workflow.task_tree.id,
        task_attachments=copied_task_attachments,
    )

    return workflow.task_tree.id


def get_workflow_preview(
    db: Session,
    name: str | None,
    user_id: uuid.UUID,
    task_data: dict | None = None,
    copy_from: uuid.UUID | None = None,
) -> WorkflowPreviewRepresentation:
    name, user_rep, source = _resolve_workflow_start(db, name, user_id, copy_from)
    # Service tasks run to determine the first form. Discard their transactional
    # writes even when the preview succeeds (e.g. number-range allocations).
    savepoint = db.begin_nested()
    try:
        return _build_workflow_preview(db, name, user_rep, source, task_data)
    finally:
        savepoint.rollback()


def _build_workflow_preview(db: Session, name: str, user_rep: UserRepresentation, source, task_data: dict | None) -> WorkflowPreviewRepresentation:
    workflow = service_workflow.start_process(name=name, created_by=user_rep)
    service_workflow.run_workflow(workflow=workflow)

    subtitle = service_workflow.get_subtitle(workflow=workflow)

    workflow_rep = WorkflowPreviewRepresentation(
        name=workflow.spec.name,
        title=service_workflow.get_workflow_title_cached(workflow.spec.name, locale=user_rep.locale),
        subtitle=subtitle,
        task=None,
    )

    usertasks = service_workflow.get_usertasks_for_user(
        workflow=workflow,
        user=user_rep,
        state="ready",
    )
    if source is not None:
        task_data = _first_task_copy_data(source, user_rep, usertasks)
    if not usertasks:
        return workflow_rep

    first_task = usertasks[0]

    if task_data is not None:
        cleaned_task_data = _clean_submitted_task_data(
            workflow=workflow,
            task=first_task,
            submitted_data=task_data,
            locale=user_rep.locale,
            raise_on_errors=source is None,
        )
        service_workflow.update_task_data(
            workflow=workflow,
            task_id=first_task.id,
            cleaned_task_data=cleaned_task_data,
        )
        first_task.data = cleaned_task_data

    enriched_task = _enrich_user_tasks_with_nested_users(
        db=db,
        usertasks=[first_task],
    )[0]
    enriched_task = _translate_UserTaskRepresentationForms(
        db=db,
        workflow_name=workflow.spec.name,
        usertask=enriched_task,
        locale=user_rep.locale,
    )

    if enriched_task.uischema and enriched_task.jsonschema:
        form_data = enriched_task.data if isinstance(enriched_task.data, dict) else None
        (
            enriched_task.uischema,
            enriched_task.jsonschema,
        ) = make_uischema_read_only(
            enriched_task.uischema,
            jsonschema=enriched_task.jsonschema,
            resolve_options=lambda path: service_workflow.get_options_for_property(workflow=workflow, task_id=first_task.id, property_path=path, form_data=form_data),
            form_data=form_data,
        )

    workflow_rep.task = enriched_task

    return workflow_rep


def _first_task_copy_data(source, user: UserRepresentation, ready_tasks: list[UserTaskWithoutNestedAssignedUserRepresentation]) -> dict:
    completed = service_workflow.get_usertasks_for_user(workflow=source, user=user, state="completed")
    first_data = {}
    for index, target in enumerate(ready_tasks):
        original = next((task for task in completed if task.name == target.name), None)
        if original is None or original.assigned_user_id != user.id:
            raise UserMayNotCopyWorkflowException()
        if index == 0:
            first_data = original.data
    return first_data


def start_workflow_with_message(db: Session, name: str, message: WorkflowMessage) -> uuid.UUID:
    """Starts a workflow with the given name, and the given user as creator. Returns the workflow ID."""
    user_rep = repository.load_user(db=db, user_id=message.sent_by_user_id)
    repository.persist_workflow_spec(db=db, name=name)

    if not service_workflow.user_may_start_workflow(name=name, user=user_rep):
        raise UserMayNotStartWorkflowException()

    workflow = service_workflow.start_process(name=name, created_by=user_rep)
    service_workflow.run_workflow(workflow=workflow)
    repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_rep.id)

    service_workflow.send_event(
        workflow=workflow,
        name=message.name,
        payload=message.data,
    )

    service_workflow.run_workflow(workflow=workflow)
    repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_rep.id)

    return workflow.task_tree.id


def receive_message(db: Session, message_name: str, correlation_key: str, data: dict, user_id: uuid.UUID | None):
    repository.store_message(
        db=db,
        message_name=message_name,
        correlation_key=correlation_key,
        data=data,
        sent_by_user_id=user_id,
        sent_by_workflow_instance_id=None,
    )


def handle_messages(db: Session):
    messages = repository.load_unprocessed_messages(db=db)
    for message in messages:
        wf_instance_ids = []

        sent_by_user = repository.load_user(db=db, user_id=message.sent_by_user_id)

        # Handle Starts
        workflow_names = service_workflow.get_workflows_to_trigger_by_start_message(
            message_name=message.name,
            user=sent_by_user,
        )
        for workflow in workflow_names:
            wf_id = start_workflow_with_message(db=db, name=workflow, message=message)
            wf_instance_ids.append(wf_id)

        # Handle Correlations
        subscriptions = list(
            repository.get_subscriptions_by_message_name_and_correlation_key(
                db=db,
                message_name=message.name,
                correlation_key=message.correlation_key,
            ),
        )
        # Resolve all workflow names for this message's subscriptions in one SELECT.
        sub_names_by_task_id = repository.get_workflow_instance_names_by_task_ids(
            db=db,
            task_ids={s.workflow_instance_task_id for s in subscriptions},
        )
        for sub in subscriptions:
            # Skip subscriptions whose workflow definition has been removed —
            # we can't run the workflow, so leave the subscription pending until the definition returns.
            sub_instance_name = sub_names_by_task_id.get(sub.workflow_instance_task_id)
            if sub_instance_name and not workflow_providers.workflow_definition_available(sub_instance_name):
                continue
            workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=sub.workflow_instance_task_id, for_update=True)
            service_workflow.send_event(
                workflow=workflow,
                name=message.name,
                payload=message.data,
            )
            service_workflow.run_workflow(workflow=workflow)
            repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=message.sent_by_user_id)

            wf_instance_ids.append(workflow.task_tree.id)

        repository.store_message_processed(db=db, message_id=message.id, processed_by_workflow_instance_ids=wf_instance_ids)


def handle_timeevents(db: Session, *, batch_size: int = 200):
    now = dt_now_naive()

    # Orphan timer events stay in status="scheduled" because we don't want to destructively
    # cancel them — the definition may come back. We must therefore remember which ones we
    # already skipped this run so the outer while-loop terminates instead of fetching the
    # same batch forever.
    seen_orphan_keys: set[tuple] = set()

    while True:
        due = repository.list_due_time_events(db=db, now=now, limit=batch_size)
        if seen_orphan_keys:
            due = [w for w in due if (w.workflow_instance_id, w.timer_task_id) not in seen_orphan_keys]
        if not due:
            break

        # Resolve all workflow names in this batch with a single SELECT, then check the
        # provider registry per name (lru-cached). This replaces what would otherwise be
        # one DB round-trip per due event.
        names_by_id = repository.get_workflow_instance_names(
            db=db,
            workflow_instance_ids={w.workflow_instance_id for w in due},
        )

        for wte in due:
            try:
                # Skip events whose workflow definition has been removed —
                # leave the timer in "scheduled" state until the definition returns.
                wte_instance_name = names_by_id.get(wte.workflow_instance_id)
                if wte_instance_name is not None and not workflow_providers.workflow_definition_available(wte_instance_name):
                    seen_orphan_keys.add((wte.workflow_instance_id, wte.timer_task_id))
                    continue

                # Keep the failure on the timer while rolling back this firing and all its event records.
                with db.begin_nested():
                    wf = repository.load_workflow_instance(db=db, workflow_id=wte.workflow_instance_id, for_update=True)

                    result: service_workflow.TimeEventResult = service_workflow.process_single_time_event(workflow=wf, wte_record=wte)

                    repository.store_workflow_instance(db=db, workflow=wf)

                    if result.outcome == "completed":
                        repository.mark_timer_completed(db, wte)
                    elif result.outcome == "reschedule":
                        repository.reschedule_cycle(
                            db,
                            wte,
                            next_due=result.next_due,
                            remaining_cycles=(result.remaining_cycles if result.remaining_cycles is not None else -1),
                        )
                    elif result.outcome == "cancelled":
                        repository.cancel_timer_for_task(db, wte)
                    elif result.outcome == "noop":
                        # Do not change the timer status; it will be re-planned by store_workflow if needed.
                        pass
                    else:
                        # Defensive default
                        repository.mark_timer_completed(db, wte)

            except Exception as ex:
                repository.fail_and_release(db, wte, err=str(ex))


def _require_definition_for_write(workflow_name: str) -> None:
    """Guard for write operations on a workflow instance.

    Read paths handle missing definitions by marking the response as read-only.
    Write paths (submit, assign, replace data, execute erroneous, …) cannot succeed
    without service-task modules or notification wiring, so we raise a specific exception
    that the FastAPI handler turns into HTTP 410 Gone. Cancel/delete are explicitly *not*
    guarded — admins must be able to clean up orphans.
    """
    if not workflow_providers.workflow_definition_available(workflow_name):
        raise WorkflowDefinitionMissingError(workflow_name)


def _mark_instance_readonly(instance: WorkflowInstanceRepresentation) -> None:
    """Mark an instance and all its tasks as read-only because its workflow definition is missing."""
    instance.is_readonly = True
    for task in instance.active_tasks:
        task.is_readonly = True
        task.can_be_assigned_as_delegate = False
    for task in instance.completed_tasks:
        task.is_readonly = True
        task.can_be_assigned_as_delegate = False
def bff_user_get_initiated_workflows(
    db: Session,
    bff_table_request_params: BffTableQuerySchemaBase,
    user_id: uuid.UUID,
):
    user = get_user(db=db, user_id=user_id)
    instances: PaginatedDataSchema[WorkflowInstanceRepresentation] = views.bff_user_get_initiated_workflows(db=db, bff_table_request_params=bff_table_request_params, user_id=user_id)

    for instance in instances.ITEMS:
        if not workflow_providers.workflow_definition_available(instance.name):
            _mark_instance_readonly(instance)
            continue
        instance.title = service_i18n.translate_string(msgid=instance.title, workflow_name=instance.name, locale=user.locale)
        for task in instance.active_tasks:
            task.title = service_i18n.translate_string(msgid=task.title, workflow_name=instance.name, locale=user.locale)

    return instances


def get_visible_workflow_instance(
    db: Session,
    user_id: uuid.UUID,
    workflow_instance_id: uuid.UUID,
) -> WorkflowInstanceWithoutTasksRepresentation | None:
    """Instance metadata for the task view, iff visible to the user.

    Visibility is the task-list scope (ready or completed participation) or
    being the initiator — the BFF ships this alongside the tasks so the task
    page needs no second source for the instance title. ``None`` (and thus an
    absent block in the response) is identical for "not visible" and "does not
    exist".
    """
    instance_row = views.get_visible_workflow_instance(
        db=db,
        user_id=user_id,
        workflow_instance_id=workflow_instance_id,
    )
    if instance_row is None:
        return None
    user = get_user(db=db, user_id=user_id)
    instance = WorkflowInstanceWithoutTasksRepresentation.model_validate(instance_row)
    if not workflow_providers.workflow_definition_available(instance.name):
        instance.is_readonly = True
    else:
        instance.title = service_i18n.translate_string(msgid=instance.title, workflow_name=instance.name, locale=user.locale)
    return instance


def bff_get_workflows_with_usertasks(
    db: Session,
    bff_table_request_params: BffTableQuerySchemaBase,
    user_id: uuid.UUID,
    state: Literal["ready", "completed"],
    workflow_names: set[str] | None = None,
):
    user = get_user(db=db, user_id=user_id)
    delegate_targets = _get_delegate_targets_for_user(db=db, user_id=user_id)
    instances: CursorPaginatedDataSchema[WorkflowInstanceRepresentation] = views.bff_get_workflows_with_usertasks(
        db=db, bff_table_request_params=bff_table_request_params, user_id=user_id, state=state, workflow_names=workflow_names
    )

    for instance in instances.ITEMS:
        if not workflow_providers.workflow_definition_available(instance.name):
            _mark_instance_readonly(instance)
            continue
        instance.title = service_i18n.translate_string(msgid=instance.title, workflow_name=instance.name, locale=user.locale)
        for task in instance.active_tasks:
            task.title = service_i18n.translate_string(msgid=task.title, workflow_name=instance.name, locale=user.locale)
            assigned_user_id = task.assigned_user.id if task.assigned_user else None
            task.can_be_assigned_as_delegate = (assigned_user_id in delegate_targets and task.assigned_delegate_user is None) if assigned_user_id else False
        for task in instance.completed_tasks:
            task.title = service_i18n.translate_string(msgid=task.title, workflow_name=instance.name, locale=user.locale)
            task.can_be_assigned_as_delegate = False

    return instances


def _enrich_user_tasks_with_nested_users(
    db: Session,
    usertasks: list[UserTaskWithoutNestedAssignedUserRepresentation],
) -> list[UserTaskRepresentation]:
    user_ids: set[uuid.UUID] = set()
    for ut in usertasks:
        for candidate in (
            ut.assigned_user_id,
            ut.assigned_delegate_user_id,
            ut.completed_by_user_id,
            ut.completed_by_delegate_user_id,
        ):
            if candidate is not None:
                user_ids.add(candidate)

    users_by_id = repository.load_users_by_ids(db=db, user_ids=user_ids)

    enriched: list[UserTaskRepresentation] = []
    for ut in usertasks:
        enriched.append(
            UserTaskRepresentation(
                **ut.model_dump(),
                assigned_user=users_by_id.get(ut.assigned_user_id),
                assigned_delegate_user=users_by_id.get(ut.assigned_delegate_user_id),
                completed_by_user=users_by_id.get(ut.completed_by_user_id),
                completed_by_delegate_user=users_by_id.get(ut.completed_by_delegate_user_id),
            ),
        )
    return enriched


def _enrich_user_tasks_with_completion_times(
    db: Session,
    usertasks: list[UserTaskRepresentation],
) -> None:
    """Fills in when each completed task was submitted, from the task rows."""
    completed_ids = {ut.id for ut in usertasks if ut.state_completed}
    if not completed_ids:
        return

    completed_at_by_id = repository.get_task_completion_times(db=db, task_ids=completed_ids)
    for ut in usertasks:
        ut.completed_at = completed_at_by_id.get(ut.id)


def _translate_UserTaskRepresentationForms(db: Session, workflow_name: str, usertask: UserTaskRepresentation, locale) -> UserTaskRepresentation:
    if usertask.jsonschema and usertask.uischema:
        translated = service_i18n.translate_form_data(
            form_data=ReactJsonSchemaFormData(
                jsonschema=usertask.jsonschema,
                uischema=usertask.uischema,
            ),
            workflow_name=workflow_name,
            locale=locale,
        )
        usertask.jsonschema = translated.jsonschema
        usertask.uischema = translated.uischema
        if usertask.lane:
            usertask.lane = service_i18n.translate_string(msgid=usertask.lane, workflow_name=workflow_name, locale=locale)
        usertask.title = service_i18n.translate_string(msgid=usertask.title, workflow_name=workflow_name, locale=locale)
    return usertask


def _get_delegate_targets_for_user(db: Session, user_id: uuid.UUID) -> set[uuid.UUID]:
    return service_user.get_active_principals_for_delegate(db=db, delegate_user_id=user_id)


def _stamp_row_ids_before_handing_out_forms(db: Session, workflow, workflow_instance_id: uuid.UUID):
    """Make sure every open form's dynamic-list rows carry an identity before the
    frontend sees them (ADR 010). Without it the frontend mints its own IDs for
    those rows, and the merge cannot match them against the stored ones.

    Stamping writes, so it is a two-step: the check runs on the instance we
    already read - and finds nothing once a task has been handed out before, which
    is the normal case. Only when something is actually missing is the instance
    re-read under a lock, because storing it writes the whole blob back and would
    otherwise discard a submission committed in the meantime."""

    if not service_workflow.stamp_missing_row_ids_for_ready_tasks(workflow):
        return workflow

    workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id, for_update=True)
    service_workflow.stamp_missing_row_ids_for_ready_tasks(workflow)
    repository.store_workflow_instance(db=db, workflow=workflow)
    return workflow


def get_usertasks_for_user_id(
    db: Session,
    user_id: uuid.UUID,
    workflow_instance_id: uuid.UUID,
    state: Literal["ready", "completed"],
) -> list[UserTaskRepresentation]:
    user = repository.load_user(db=db, user_id=user_id)
    try:
        workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id)
    except NoResultFound:
        # Unknown instance ids answer with the same empty shape as instances the
        # user is simply not involved in — the route must not be an existence
        # oracle (and must not 500 on stale deep links).
        return []
    if state == "ready" and workflow_providers.workflow_definition_available(workflow.spec.name):
        workflow = _stamp_row_ids_before_handing_out_forms(db=db, workflow=workflow, workflow_instance_id=workflow_instance_id)

    delegate_targets = _get_delegate_targets_for_user(db=db, user_id=user_id)
    usertasks = service_workflow.get_usertasks_for_user(
        workflow=workflow,
        user=user,
        state=state,
        delegation_targets=delegate_targets,
    )

    usertasks = _enrich_user_tasks_with_nested_users(db=db, usertasks=usertasks)
    _enrich_user_tasks_with_completion_times(db=db, usertasks=usertasks)
    usertasks = [_translate_UserTaskRepresentationForms(db=db, workflow_name=workflow.spec.name, usertask=ut, locale=user.locale) for ut in usertasks]

    # If the workflow definition has been removed, the workflow can no longer be progressed.
    # Mark all tasks as read-only so the frontend can disable actions.
    if not workflow_providers.workflow_definition_available(workflow.spec.name):
        for ut in usertasks:
            ut.is_readonly = True
            ut.can_be_assigned_as_delegate = False
            ut.can_be_unassigned = False
            ut.can_cancel_workflow = False
            ut.can_delete_workflow = False

    return usertasks


def _clean_submitted_task_data(workflow, task, submitted_data, locale: str, raise_on_errors: bool = True):
    """Validate and clean a payload from a user form submission.

    The payload typically only contains the fields the frontend knows about.
    Unknown / technical properties are removed deliberately and hidden fields
    are stripped. With ``raise_on_errors=False`` the cleaned data is returned even
    when it does not validate - for data that lands in a form to be edited anyway,
    such as the stored data of a task being copied."""

    assert task.uischema and task.jsonschema
    form = ReactJsonSchemaFormData(jsonschema=task.jsonschema, uischema=task.uischema)
    form = service_i18n.translate_form_data(form_data=form, workflow_name=workflow.spec.name, locale=locale)
    options_folder = workflow_providers.get_workflow_directory(workflow.spec.name) / "options"

    functions_env = workflow_providers.get_workflow_functions_env(workflow.spec.name)

    validation_result = service_form.validate_task_data(
        form=form,
        task_data=submitted_data,
        options_folder=options_folder,
        functions_env=functions_env,
        authoritative_disabled_values=task.data if isinstance(task.data, dict) else {},
        locale=locale,
    )

    if validation_result.error_schema and raise_on_errors:
        log.error("Errors during validation of submitted task data" + str(validation_result.error_schema))
        raise ValidationResultContainsErrors(message="Errors during validation of submitted task data", error_schema=validation_result.error_schema)

    service_form.remove_static_text_fields(validation_result.task_data, task.jsonschema)
    return validation_result.task_data


def _persist_copied_attachments(
    db: Session,
    workflow_instance_id: uuid.UUID,
    task_attachments: list[tuple[uuid.UUID, list[UploadedAttachmentRepresentation]]],
) -> None:
    if not task_attachments:
        return

    seen_workflow_attachment_ids: set[uuid.UUID] = set()

    for task_id, attachments in task_attachments:
        for attachment in attachments:
            attachment_obj = repository.find_attachment_by_id(
                db=db,
                attachment_id=attachment.id,
            )
            if attachment_obj is None:
                raise AttachmentNotFoundException()

            if attachment_obj.id not in seen_workflow_attachment_ids:
                store_attachment_for_workflow_instance(
                    db=db,
                    workflow_instance_id=workflow_instance_id,
                    attachment_id=attachment_obj.id,
                    filename=attachment.filename,
                )
                seen_workflow_attachment_ids.add(attachment_obj.id)

            store_attachment_for_task(
                db=db,
                task_id=task_id,
                attachment_id=attachment_obj.id,
                filename=attachment.filename,
            )


def submit_task_data(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    task_data: dict,
    delegate_comment: str | None = None,
):
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    user = repository.load_user(db=db, user_id=user_id)
    delegation_targets = _get_delegate_targets_for_user(db=db, user_id=user_id)

    # prohibit misuse of the API, by checking that the task_id is really a ready task of the user who submitted data for it:
    usertasks: list[UserTaskWithoutNestedAssignedUserRepresentation] = service_workflow.get_usertasks_for_user(
        workflow=workflow,
        user=user,
        state="ready",
        delegation_targets=delegation_targets,
    )
    if task_id not in [t.id for t in usertasks]:
        raise TaskIsNotInReadyUsertasksException()

    # Decide who may submit before anything is written: a rejected submission
    # must not have stored a file or removed an attachment on its way here.
    assigned_delegate_user_id = service_workflow.get_assigned_delegate_user(
        workflow=workflow,
        task_id=task_id,
    )
    assigned_user_id = service_workflow.get_assigned_user(
        workflow=workflow,
        task_id=task_id,
    )

    if assigned_delegate_user_id is not None and assigned_user_id == user.id and assigned_delegate_user_id != user.id:
        raise TaskIsNotInReadyUsertasksException()

    acting_user_id: uuid.UUID | None = None
    comment_to_store: str | None = None
    if assigned_user_id is not None and assigned_user_id != user.id:
        if assigned_delegate_user_id != user.id:
            raise TaskIsNotInReadyUsertasksException()
        acting_user_id = assigned_user_id
        comment_to_store = delegate_comment

    # process attachments START
    # Files are taken out of the payload before validation and stored only afterwards.
    # Replacing them by their reference here is not an optimisation but a requirement:
    # the validation schema has no 'datauri' property (remove_data_uri_fields) and sets
    # additionalProperties=False, so a raw datauri node would not survive the cleaning.
    task_data, pending_uploads = _extract_datauri_uploads(task_data)

    task = next(t for t in usertasks if t.id == task_id)
    assert task.uischema and task.jsonschema
    # Now the JSON is much smaller. We validate the new JSON which just contains the references to the files.
    cleaned_task_data = _clean_submitted_task_data(
        workflow=workflow,
        task=task,
        submitted_data=task_data,
        locale=user.locale,
    )  # may raise ValidationResultContainsErrors - nothing has been stored at this point

    # Only now, for the references the cleaning kept: a file whose field is disabled,
    # hidden or unknown never reaches the database.
    _materialise_uploads(
        db=db,
        workflow_instance_id=workflow.task_tree.id,
        task_id=task.id,
        cleaned_task_data=cleaned_task_data,
        pending=pending_uploads,
    )

    # Now, we are going to extract all attachments, and cleanup the remaining
    # If illegal attachments had been attached before, they will be cleaned up here.
    attachements = get_attachments(cleaned_task_data)
    _delete_unused_attachments(db, workflow.task_tree.id, task.id, attachements)
    # process attachments END

    result = service_workflow.execute_user_task(
        workflow,
        user,
        task_id,
        cleaned_task_data,
        acting_user_id=acting_user_id,
        delegate_comment=comment_to_store,
    )
    repository.store_workflow_instance(db, workflow, user.id)
    return result, workflow.task_tree.id


def get_allowed_workflows_to_start(db: Session, user_id: uuid.UUID):
    user = repository.load_user(db=db, user_id=user_id)
    locale = user.locale

    workflows = [
        WorkflowRepresentation(
            name=name,
            title=service_workflow.get_workflow_title_cached(name, locale=locale),
        )
        for name in service_workflow.get_allowed_workflow_names_to_start(user=user)
    ]

    workflows.sort(key=lambda x: x.title)  # sort by title
    return workflows


def assign_task_to_me(db: Session, user_id: uuid.UUID, task_id: uuid.UUID):
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    user = repository.load_user(db=db, user_id=user_id)
    assigned_user_id = service_workflow.get_assigned_user(
        workflow=workflow,
        task_id=task_id,
    )

    if assigned_user_id is None:
        service_workflow.assign_task(workflow=workflow, task_id=task_id, user=user)
        service_workflow.set_allow_unassign(workflow=workflow, task_id=task_id)
        repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_id)
    elif assigned_user_id != user.id:
        if not service_user.is_active_delegate_for(
            db=db,
            delegate_user_id=user.id,
            principal_user_id=assigned_user_id,
        ):
            raise TaskAlreadyAssignedToDifferentUserException()

        principal_user = repository.load_user(db=db, user_id=assigned_user_id)
        service_workflow.assign_task(
            workflow=workflow,
            task_id=task_id,
            user=principal_user,
            delegate_user=user,
        )
        repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_id)


def unassign_task_from_me(db: Session, user_id: uuid.UUID, task_id: uuid.UUID):
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    task = workflow.get_task_from_id(task_id=task_id)

    if service_workflow.is_task_completed(workflow=workflow, task_id=task_id):
        raise TaskCannotBeUnassignedException()

    assigned_user_id = service_workflow.get_assigned_user(
        workflow=workflow,
        task_id=task_id,
    )
    assigned_delegate_user_id = service_workflow.get_assigned_delegate_user(
        workflow=workflow,
        task_id=task_id,
    )
    can_unassign = service_workflow.can_be_unassigned(
        workflow=workflow,
        task_id=task_id,
    )
    if assigned_delegate_user_id == user_id:
        service_workflow.unassign_delegate_from_task(workflow=workflow, task_id=task_id)
    elif assigned_user_id == user_id and assigned_delegate_user_id is not None:
        service_workflow.unassign_delegate_from_task(workflow=workflow, task_id=task_id)
    elif can_unassign and assigned_user_id == user_id:
        service_workflow.unassign_task(workflow=workflow, task_id=task_id)
    repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_id)


def _resolve_accessible_usertask(
    db: Session, user_id: uuid.UUID, task_id: uuid.UUID, *, include_completed: bool = True,
) -> tuple[Any, UserTaskWithoutNestedAssignedUserRepresentation]:
    """Load the workflow and a task the user may access in the requested states."""
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id)
    user = repository.load_user(db=db, user_id=user_id)
    delegation_targets = _get_delegate_targets_for_user(db=db, user_id=user_id)
    usertasks = service_workflow.get_usertasks_for_user(
        workflow=workflow,
        user=user,
        state=["ready", "completed"] if include_completed else "ready",
        delegation_targets=delegation_targets,
    )
    task = next((t for t in usertasks if t.id == task_id), None)
    if task is None:
        raise TaskIsNotInReadyUsertasksException()
    return workflow, task


class _FormTemplateTask(NamedTuple):
    workflow_name: str
    stable_task_key: str
    jsonschema: dict
    uischema: dict
    template_mode: str


def _resolve_form_template_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> _FormTemplateTask:
    """Loads the live task the user may access and derives template scope + schema from it."""
    try:
        workflow, task = _resolve_accessible_usertask(db, user_id, task_id, include_completed=False)
    except (NoResultFound, TaskIsNotInReadyUsertasksException):
        raise TaskNotAccessibleException() from None
    if not task.jsonschema:
        raise FormTemplatesNotAvailableException()

    # The form-level template_mode lives in the uischema root; absent only for form-less tasks.
    template_mode = (task.uischema or {}).get(TEMPLATE_MODE_UISCHEMA_KEY, TemplateMode.OFF)
    return _FormTemplateTask(
        workflow_name=workflow.spec.name,
        stable_task_key=task.name,
        jsonschema=task.jsonschema,
        uischema=task.uischema or {},
        template_mode=template_mode,
    )


def _visible_template_data(resolved: _FormTemplateTask, data: dict) -> dict:
    """Drop values of currently hidden fields so they never enter a template."""
    form_spec = ReactJsonSchemaFormData(jsonschema=resolved.jsonschema, uischema=resolved.uischema)
    return service_workflow.strip_hidden_field_values(resolved.workflow_name, form_spec, data)


def list_form_templates(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> tuple[list[WorkflowUserFormTemplate], str]:
    resolved = _resolve_form_template_task(db=db, user_id=user_id, task_id=task_id)
    if resolved.template_mode == TemplateMode.OFF:
        return [], resolved.template_mode

    rows = (
        db.execute(
            select(WorkflowUserFormTemplate)
            .where(
                WorkflowUserFormTemplate.user_id == user_id,
                WorkflowUserFormTemplate.workflow_name == resolved.workflow_name,
                WorkflowUserFormTemplate.task_name == resolved.stable_task_key,
            )
            .order_by(WorkflowUserFormTemplate.template_name, WorkflowUserFormTemplate.updated_at),
        )
        .scalars()
        .all()
    )
    for row in rows:
        db.expunge(row)
    return rows, resolved.template_mode


def save_form_template(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    template_name: str,
    template_data: dict,
) -> WorkflowUserFormTemplate:
    resolved = _resolve_form_template_task(db=db, user_id=user_id, task_id=task_id)
    if resolved.template_mode == TemplateMode.OFF:
        raise FormTemplatesDisabledException()

    name = (template_name or "").strip()
    if not name:
        raise ValueError("template_name must not be empty")

    visible_data = _visible_template_data(resolved, template_data)
    kept, _skipped = service_form.filter_template_data(
        jsonschema=resolved.jsonschema,
        data=visible_data,
        mode=resolved.template_mode,
        apply_value_rule=True,
    )

    existing = db.execute(
        select(WorkflowUserFormTemplate).where(
            WorkflowUserFormTemplate.user_id == user_id,
            WorkflowUserFormTemplate.workflow_name == resolved.workflow_name,
            WorkflowUserFormTemplate.task_name == resolved.stable_task_key,
            WorkflowUserFormTemplate.template_name == name,
        ),
    ).scalar()

    if existing is not None:
        # Overwrite supports the "apply, correct, save again" workflow from the ADR.
        existing.template_data = kept
        existing.updated_at = dt_now_naive()
        row = existing
    else:
        row = WorkflowUserFormTemplate(
            user_id=user_id,
            workflow_name=resolved.workflow_name,
            task_name=resolved.stable_task_key,
            template_name=name,
            template_data=kept,
        )
        db.add(row)

    db.flush()
    return row


def preview_form_template(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    template_data: dict,
) -> FormTemplateResult:
    """Previews what a save would store: the eligible, non-empty subset plus the excluded fields."""
    resolved = _resolve_form_template_task(db=db, user_id=user_id, task_id=task_id)
    if resolved.template_mode == TemplateMode.OFF:
        raise FormTemplatesDisabledException()

    visible_data = _visible_template_data(resolved, template_data)
    return service_form.resolve_template_data(jsonschema=resolved.jsonschema, data=visible_data, mode=resolved.template_mode, apply_value_rule=True)


def resolve_form_template(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    template_id: uuid.UUID,
) -> FormTemplateResult:
    resolved = _resolve_form_template_task(db=db, user_id=user_id, task_id=task_id)
    if resolved.template_mode == TemplateMode.OFF:
        raise FormTemplatesDisabledException()

    row = db.execute(
        select(WorkflowUserFormTemplate).where(WorkflowUserFormTemplate.id == template_id),
    ).scalar()
    if row is None or row.user_id != user_id:
        raise TemplateNotFoundException()
    if row.workflow_name != resolved.workflow_name or row.task_name != resolved.stable_task_key:
        raise TemplateNotFoundException()

    return service_form.resolve_template_data(jsonschema=resolved.jsonschema, data=row.template_data, mode=resolved.template_mode, apply_value_rule=False)


def delete_form_template(db: Session, user_id: uuid.UUID, template_id: uuid.UUID) -> None:
    row = db.execute(
        select(WorkflowUserFormTemplate).where(WorkflowUserFormTemplate.id == template_id),
    ).scalar()
    if row is None or row.user_id != user_id:
        # 404 (not 403) so the existence of another user's template is not leaked.
        raise TemplateNotFoundException()
    db.delete(row)
    db.flush()


class PropertyOptionsPage(NamedTuple):
    options: list[tuple[str, str]]
    has_more: bool
    next_offset: int | None


def search_property_options(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    property_path: list[str | int],
    search: str,
    include_value: str | list[str] | None,
    form_data: dict | None,
    offset: int = 0,
) -> PropertyOptionsPage:
    workflow, _usertask = _resolve_accessible_usertask(db=db, user_id=user_id, task_id=task_id)
    offset = max(offset, 0)

    # Workflow definition missing — we can't load remote options (the options/ folder and
    # service functions are gone). Echo back only the already-selected values so the form
    # can still render its read-only state without "unknown value" gaps.
    if not workflow_providers.workflow_definition_available(workflow.spec.name):
        echoed: list[tuple[str, str]] = []
        if isinstance(include_value, list):
            echoed = [(v, v) for v in include_value]
        elif include_value:
            echoed = [(include_value, include_value)]
        return PropertyOptionsPage(options=echoed, has_more=False, next_offset=None)

    options = service_workflow.get_options_for_property(
        workflow=workflow,
        task_id=task_id,
        property_path=property_path,
        form_data=form_data,
    )

    options_by_value = []

    # add the current selected element(s)
    if include_value and isinstance(include_value, list):
        for val in include_value:
            for o in options:
                if o[0] == val:
                    options_by_value.append(o)

    elif include_value:
        for o in options:
            if o[0] == include_value:
                options_by_value.append(o)

    options.sort(key=lambda x: x[1])  # sort according to the label
    if (("new", "- New -")) in options:
        # Workaround to always have the 'New' option at the top
        index_to_move = options.index(("new", "- New -"))
        element = options.pop(index_to_move)
        options.insert(0, element)

    for word in search.split():
        options = [x for x in options if word.lower() in x[1].lower() or word.lower() in x[0].lower()]

    options_limit = service_form.DEFAULT_OPTIONS_LIMIT
    try:
        task = workflow.get_task_from_id(task_id)
        formdata = service_workflow.get_react_json_schema_form_data(task=task)
        options_limit = service_form.get_options_limit(
            jsonschema=formdata.jsonschema,
            path=property_path,
        )
    except Exception:
        options_limit = service_form.DEFAULT_OPTIONS_LIMIT

    total = len(options)
    if options_limit is not None:
        page_end = offset + options_limit
        options = options[offset:page_end]
        has_more = page_end < total
    else:
        options = options[offset:]
        has_more = False

    if offset == 0:
        for val in options_by_value:
            if val[0] not in {o[0] for o in options}:
                options.append(val)

    return PropertyOptionsPage(
        options=options,
        has_more=has_more,
        next_offset=offset + options_limit if has_more and options_limit is not None else None,
    )


def strip_hidden_form_fields(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    form_data: dict,
) -> dict:
    """Return ``form_data`` without values of currently hidden fields (for read-only views)."""
    workflow, task = _resolve_accessible_usertask(db=db, user_id=user_id, task_id=task_id)

    # No definition -> hide-if cannot be evaluated; return unchanged (mirrors search_property_options).
    if not workflow_providers.workflow_definition_available(workflow.spec.name):
        return form_data

    form_spec = ReactJsonSchemaFormData(jsonschema=task.jsonschema, uischema=task.uischema)
    return service_workflow.strip_hidden_field_values(workflow.spec.name, form_spec, form_data)


# Namespace for the placeholder ids that mark a file as "submitted in this request,
# not stored yet". Derived from the content hash, so the same file appearing twice in
# one payload collapses into a single upload.
class _PendingUpload(NamedTuple):
    data: bytes
    filename: str
    mimetype: str | None
    hash: str


def _extract_datauri_uploads(task_data) -> tuple[Any, dict[str, _PendingUpload]]:
    """Replace every datauri in the payload by an attachment reference and return
    the file contents keyed by the reference's id.

    Nothing is stored here: form validation decides which of these references
    survives, and only those become attachments. A datauri the engine cannot
    read is reported as a validation error rather than dropped.

    The id is what marks a reference as ours: the attachment node admits no
    other key (additionalProperties is False) and validation hands back a deep
    copy, so nothing else survives to recognise the node by."""
    pending: dict[str, _PendingUpload] = {}

    def extract(datauri: str) -> dict:
        # One parse: DataURI re-runs the regex and the base64 decode on every
        # property access, which is expensive for multi-megabyte payloads.
        mimetype, filename, _charset, _is_base64, data = DataURI(datauri)._parse

        assert filename is not None

        hash = hashlib.sha256(data).hexdigest()
        placeholder_id = uuid.uuid4()
        pending[str(placeholder_id)] = _PendingUpload(data=data, filename=filename, mimetype=mimetype, hash=hash)
        return UploadedAttachmentRepresentation(
            id=placeholder_id,
            hash=hash,
            filename=filename,
            mimetype=mimetype,
        ).model_dump()

    task_data = iterate_and_replace_datauri(task_data, extract)

    # Whatever still carries a "datauri" here could not be read. Saying so is the
    # point: the cleaning would drop the key as unknown, the merge would put the
    # submitted file name onto the reference that is already stored, and the
    # client would get a 200 showing the previous file under the new name.
    unreadable = [path for path, node in _iter_dicts(task_data) if "datauri" in node]
    if unreadable:
        error_schema: dict = {}
        for path in unreadable:
            set_nested_error(error_schema, path, "The file could not be read.")
        raise ValidationResultContainsErrors(
            message="Errors during validation of submitted task data",
            error_schema=error_schema,
        )

    return task_data, pending


def _iter_dicts(node, path=()):
    """Yield ``(path, dict)`` for every dict inside a JSON structure - the live
    objects, so callers can rewrite them in place."""
    if isinstance(node, dict):
        yield list(path), node
        for key, value in node.items():
            yield from _iter_dicts(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _iter_dicts(value, (*path, index))


def _materialise_uploads(
    db: Session,
    workflow_instance_id: uuid.UUID,
    task_id: uuid.UUID,
    cleaned_task_data,
    pending: dict[str, _PendingUpload],
) -> None:
    """Store the files whose reference survived validation, link them to the
    instance and to the task, and replace the placeholder ids by the ids storage
    assigned - store_attachment deduplicates by hash and hands back a row that
    may already exist. References the cleaning dropped (hidden, unknown) or
    replaced by the authoritative value (disabled) are gone by now, so their
    files are never stored."""
    if not pending:
        return

    stored: set[str] = set()
    for _path, node in list(_iter_dicts(cleaned_task_data)):
        # A form field may well be called "id" and hold anything - only a string
        # can be one of our placeholders, and only a string may be looked up.
        placeholder_id = node.get("id")
        if not isinstance(placeholder_id, str):
            continue
        upload = pending.get(placeholder_id)
        if upload is None:
            continue
        # store_attachment deduplicates by hash, so the same file arriving in
        # several fields ends up as one attachment with one id.
        attachment = store_attachment(
            db=db,
            filename=upload.filename,
            mimetype=upload.mimetype,
            data=upload.data,
            hash=upload.hash,
        )
        store_attachment_for_workflow_instance(
            db=db,
            workflow_instance_id=workflow_instance_id,
            attachment_id=attachment.id,
            filename=upload.filename,
        )
        store_attachment_for_task(
            db=db,
            task_id=task_id,
            attachment_id=attachment.id,
            filename=upload.filename,
        )
        node["id"] = str(attachment.id)
        stored.add(placeholder_id)

    for key in pending.keys() - stored:
        log.warning(
            "Submitted file %r was not stored, its field did not survive validation (instance=%s task=%s)",
            pending[key].filename, workflow_instance_id, task_id,
        )


def _delete_unused_attachments(
    db: Session,
    workflow_instance_id: uuid.UUID,
    task_id: uuid.UUID,
    attachments: list[UploadedAttachmentRepresentation],
):
    delete_ids = []

    current_task_attachments_by_task = repository.find_task_attachments_by_task_id(
        db=db,
        task_id=task_id,
    )

    for ca in current_task_attachments_by_task:
        if not any([ga.hash == ca.attachment.hash for ga in attachments]):
            delete_ids.append(ca.attachment.id)
            db.delete(ca)

    current_task_attachments_by_workflow = repository.find_task_attachments_by_worfklow_instance_id(
        db=db,
        workflow_instance_id=workflow_instance_id,
    )

    current_workflow_attachments = repository.find_workflow_instance_attachments_by_worfklow_instance_id(
        db=db,
        workflow_instance_id=workflow_instance_id,
    )

    for ca in current_workflow_attachments:
        if not any([ga.hash == ca.attachment.hash for ga in attachments]):
            if not any(
                [ga.attachment.hash == ca.attachment.hash for ga in current_task_attachments_by_workflow],
            ):
                delete_ids.append(ca.attachment.id)
                db.delete(ca)

    db.flush()

    delete_ids = list(set(delete_ids))  # remove duplicate entries
    for deleteid in delete_ids:
        repository.delete_dangling_attachment(db=db, attachment_id=deleteid)

    db.flush()


def find_attachment_by_hash(db: Session, workflow_instance_id: uuid.UUID, hash: str):
    attachments = repository.find_task_attachments_by_worfklow_instance_id(
        db=db,
        workflow_instance_id=workflow_instance_id,
    )
    att: WorkflowInstanceTaskAttachment | None = next(
        (a for a in attachments if a.attachment.hash == hash),
        None,
    )
    if att is None:
        raise AttachmentNotFoundException()
    if not att.attachment.file:
        raise RuntimeError(f"Attachment content missing for hash={hash}")
    return Attachment(
        id=att.id,
        hash=att.attachment.hash,
        filename=att.filename,
        mimetype=att.attachment.mimetype,
        data=get_file_content(att.attachment.file.file_id),
    )


def find_all_workflow_attachments(db: Session, workflow_instance_id: uuid.UUID):
    attachments = repository.find_task_attachments_by_worfklow_instance_id(
        db=db,
        workflow_instance_id=workflow_instance_id,
    )
    result: list[Attachment] = []
    for att in attachments:
        if not att.attachment.file:
            raise RuntimeError(f"Attachment content missing for hash={att.attachment.hash}")
        result.append(
            Attachment(
                id=att.id,
                hash=att.attachment.hash,
                filename=att.filename,
                mimetype=att.attachment.mimetype,
                data=get_file_content(att.attachment.file.file_id),
            ),
        )
    return result


def verify_assigned_user_and_download_attachment(
    db: Session,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    hash: str,
) -> Attachment:
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id)
    assert service_workflow.is_assigned_to_task(
        workflow=workflow,
        task_id=task_id,
        user_id=user_id,
    ) or service_workflow.is_delegate_assigned_to_task(
        workflow=workflow,
        task_id=task_id,
        user_id=user_id,
    )

    return download_attachment(db=db, task_id=task_id, hash=hash)


def download_attachment(
    db: Session,
    task_id: uuid.UUID,
    hash: str,
) -> Attachment:
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id)

    attachments = repository.find_task_attachments_by_worfklow_instance_id(
        db=db,
        workflow_instance_id=workflow.task_tree.id,
    )
    att: WorkflowInstanceTaskAttachment | None = next(
        (a for a in attachments if a.attachment.hash == hash),
        None,
    )
    if att is None:
        raise AttachmentNotFoundException()
    if not att.attachment.file:
        raise RuntimeError(f"Attachment content missing for hash={hash}")

    return Attachment(
        id=att.id,
        hash=att.attachment.hash,
        filename=att.filename,
        mimetype=att.attachment.mimetype,
        data=get_file_content(att.attachment.file.file_id),
    )


def get_user_by_email(db: Session, email: str):
    return repository.load_user_by_email(db=db, email=email)


def get_user(db: Session, user_id: uuid.UUID) -> UserRepresentation:
    return repository.load_user(db=db, user_id=user_id)


def list_users(db: Session, user_id: uuid.UUID) -> UserRepresentation:
    return repository.load_user(db=db, user_id=user_id)


def refresh_get_workflow_spec(db: Session, name: str, version: int | None, file_type: str) -> WorkflowSpecRepresentation:
    repository.persist_workflow_spec(db=db, name=name)
    spec = views.get_workflow_spec(db=db, name=name, version=version)
    if spec is None:
        raise WorkflowSpecNotFoundException()

    return WorkflowSpecRepresentation.model_validate(
        dict(spec.__dict__, files=[x for x in spec.files if x.file_type == file_type]),
    )


def is_completed(
    db: Session,
    workflow_instance_id: uuid.UUID,
) -> bool:
    workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id)
    return service_workflow.is_workflow_completed(workflow)


def is_faulty(
    db: Session,
    workflow_instance_id: uuid.UUID,
) -> bool:
    workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id)
    faulty_tasks = service_workflow.get_faulty_tasks(workflow)
    return len(faulty_tasks) > 0


def user_cancel_workflow(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, reason: str):
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    can_cancel = service_workflow.can_user_cancel_workflow(
        workflow=workflow,
        task_id=task_id,
        user_id=user_id,
    )
    if can_cancel:
        service_workflow.cancel_workflow(workflow=workflow)
        repository.store_workflow_instance(db=db, workflow=workflow, triggered_by=user_id)
        repository.set_workflow_instance_cancelled(db=db, workflow_instance_id=workflow.task_tree.id, cancelled_by_id=user_id, reason=reason)


def user_delete_workflow(db: Session, user_id: uuid.UUID, task_id: uuid.UUID):
    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    can_delete = service_workflow.can_user_delete_workflow(
        workflow=workflow,
        task_id=task_id,
        user_id=user_id,
    )
    if can_delete:
        repository.delete_workflow_instance(db=db, workflow=workflow)


#### Statistics ####


def get_workflow_statistics(db: Session, user_id: uuid.UUID):
    user = repository.load_user(db=db, user_id=user_id)
    locale = user.locale

    workflows = [
        WorkflowStatisticsRepresentation(
            name=wf_name,
            title=service_workflow.get_workflow_title_cached(wf_name, locale=locale),
            estimated_saved_mins_per_instance=service_workflow.get_workflow_saved_minutes_per_instance_cached(wf_name),
        )
        for wf_name in service_workflow.get_all_activated_workflow_names()
    ]

    for wfstats in workflows:
        stats = views.get_workflow_statistics(db=db, workflow_name=wfstats.name)
        wfstats.active_instances = stats["active_instances"]
        wfstats.completed_instances = stats["completed_instances"]
        wfstats.estimated_instances_per_year = stats["estimated_instances_per_year"]
        wfstats.estimated_savings_per_year = (wfstats.estimated_instances_per_year * wfstats.estimated_saved_mins_per_instance) / 60.0

    workflows.sort(key=lambda x: x.title)  # sort by title

    return workflows


#### Admin ####


def is_global_admin(db: Session, user_id):
    user = get_user(db=db, user_id=user_id)
    return "wf-admin" in user.roles


def get_workflow_names_the_user_is_admin_for(db: Session, user_id):
    """
    Retrieves the names of workflows for which the specified user has administrative rights.

    This function checks if the user is a global administrator. If so, it returns all
    workflow names.
    If not, it only returns workflows for which the user belongs to a wf-owner role.

    Args:
        db (Session): The database session.
        user_id (uuid.UUID): The identifier of the user for whom to retrieve admin workflow names.

    Returns:
        set: A set containing the names of workflows the user can administrate.
    """
    wfnames = set()
    if is_global_admin(db=db, user_id=user_id):
        workflow_names_from_files = set(service_workflow.get_all_activated_workflow_names())
        workflow_names_from_db = set(views.get_distinct_workflow_names_from_db(db=db))
        wfnames = workflow_names_from_files | workflow_names_from_db
    else:
        role_to_workflow_names_map = service_workflow.get_wf_owner_role_to_workflow_mapping()
        user = get_user(db=db, user_id=user_id)
        wfnames = {wfname for role in user.roles for wfname in role_to_workflow_names_map.get(role, [])}

    return wfnames


def require_workflow_admin_by_task_id(db, user_id, task_id):
    is_global_workflow_admin = is_global_admin(db=db, user_id=user_id)
    if not is_global_workflow_admin:
        allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)
        task = views.get_single_task(db=db, task_id=task_id)
        if task.workflow_instance.name not in allowed_workflow_names:
            raise UserMayNotAdministrateThisWorkflowException(f"User is not admin for workflow {task.workflow_instance.name}")


def require_workflow_admin_by_instance_id(db, user_id, instance_id):
    is_global_workflow_admin = is_global_admin(db=db, user_id=user_id)
    if not is_global_workflow_admin:
        allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)
        instance = views.get_workflow_by_instance_id(db=db, workflow_instance_id=instance_id)
        if instance.name not in allowed_workflow_names:
            raise UserMayNotAdministrateThisWorkflowException(f"User is not admin for workflow {instance.name}")


def bff_admin_get_all_tasks(db: Session, user_id: uuid.UUID, bff_table_request_params: BffTableQuerySchemaBase):
    allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)
    tasks = views.bff_admin_get_all_tasks(
        db=db,
        bff_table_request_params=bff_table_request_params,
        allowed_workflow_names=allowed_workflow_names,
    )

    for task in tasks.ITEMS:
        if not workflow_providers.workflow_definition_available(task.workflow_instance.name):
            task.is_readonly = True
            task.workflow_instance.is_readonly = True
            task.can_be_unassigned = False

    return tasks


def bff_admin_get_all_workflow_instances(db: Session, user_id: uuid.UUID, bff_table_request_params: BffTableQuerySchemaBase):
    user = get_user(db=db, user_id=user_id)
    allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)
    instances = views.bff_admin_get_all_workflow_instances(
        db=db,
        bff_table_request_params=bff_table_request_params,
        allowed_workflow_names=allowed_workflow_names,
    )

    for instance in instances.ITEMS:
        if not workflow_providers.workflow_definition_available(instance.name):
            _mark_instance_readonly(instance)
            continue
        instance.title = service_i18n.translate_string(msgid=instance.title, workflow_name=instance.name, locale=user.locale)
        for task in instance.active_tasks:
            task.title = service_i18n.translate_string(msgid=task.title, workflow_name=instance.name, locale=user.locale)
        for task in instance.completed_tasks:
            task.title = service_i18n.translate_string(msgid=task.title, workflow_name=instance.name, locale=user.locale)

    return instances


def bff_admin_get_all_users(db: Session, user_id: uuid.UUID, bff_table_request_params: BffTableQuerySchemaBase):
    if not is_global_admin(db=db, user_id=user_id):
        raise UserMayNotAdministrateUsersException()
    return views.bff_admin_get_all_users(db=db, bff_table_request_params=bff_table_request_params)


def admin_get_user_detail(db: Session, admin_user_id: uuid.UUID, target_user_id: uuid.UUID):
    if not is_global_admin(db=db, user_id=admin_user_id):
        raise UserMayNotAdministrateUsersException()
    return views.admin_get_user_detail(db=db, user_id=target_user_id)


def admin_set_user_delegations(
    db: Session,
    admin_user_id: uuid.UUID,
    principal_user_id: uuid.UUID,
    delegations: list[tuple[uuid.UUID, datetime.datetime | None]],
):
    if not is_global_admin(db=db, user_id=admin_user_id):
        raise UserMayNotAdministrateUsersException()

    service_user.set_user_delegations(
        db=db,
        principal_user_id=principal_user_id,
        delegations=[(delegate_id, valid_until) for delegate_id, valid_until in delegations],
    )

    return views.admin_get_user_detail(db=db, user_id=principal_user_id)


def admin_get_single_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID):
    require_workflow_admin_by_task_id(db=db, user_id=user_id, task_id=task_id)
    task = views.admin_get_single_task(db=db, task_id=task_id)
    if not workflow_providers.workflow_definition_available(task.workflow_instance.name):
        task.is_readonly = True
        task.workflow_instance.is_readonly = True
        task.can_be_unassigned = False
    return task


def admin_download_attachment(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, hash: str) -> Attachment:
    require_workflow_admin_by_task_id(db=db, user_id=user_id, task_id=task_id)
    return download_attachment(db=db, task_id=task_id, hash=hash)


def admin_replace_task_data(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, task_data: dict):

    require_workflow_admin_by_task_id(db=db, user_id=user_id, task_id=task_id)

    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)

    service_workflow.replace_task_data(
        workflow=workflow,
        task_id=task_id,
        task_data=task_data,
    )

    repository.store_workflow_instance(db=db, workflow=workflow)


def admin_execute_erroneous_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> tuple[uuid.UUID, RetryOutcome]:
    """Re-runs an erroneous task. Returns the instance id and what came of the run.

    A run that fails is stored as well: whichever task ended in error keeps
    that state and gets the new stack trace, which is what the administrator
    needs to see.
    """
    require_workflow_admin_by_task_id(db=db, user_id=user_id, task_id=task_id)

    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    outcome = service_workflow.execute_erroneous_task(workflow=workflow, task_id=task_id)
    repository.store_workflow_instance(db=db, workflow=workflow)
    return workflow.task_tree.id, outcome


def admin_cancel_workflow(db: Session, user_id: uuid.UUID, workflow_instance_id: uuid.UUID, reason: str):

    require_workflow_admin_by_instance_id(db=db, user_id=user_id, instance_id=workflow_instance_id)

    workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id, for_update=True)

    # A completed instance has nothing left to cancel: it either reached its end or
    # was cancelled before. Cancelling it again would only flip the instance to
    # unsuccessful and report success to the caller.
    if service_workflow.is_workflow_completed(workflow):
        raise WorkflowInstanceAlreadyFinishedException(workflow_instance_id)

    service_workflow.cancel_workflow(workflow=workflow)
    repository.store_workflow_instance(db=db, workflow=workflow)
    repository.set_workflow_instance_cancelled(db=db, workflow_instance_id=workflow_instance_id, cancelled_by_id=user_id, reason=reason)


def admin_delete_workflow(db: Session, user_id: uuid.UUID, workflow_instance_id: uuid.UUID):
    if not is_global_admin(db=db, user_id=user_id):
        raise UserMayNotAdministrateThisWorkflowException("Only a global admin may delete a workflow instance")

    workflow = repository.load_workflow_instance(db=db, workflow_id=workflow_instance_id, for_update=True)
    repository.delete_workflow_instance(db=db, workflow=workflow)
    log.info(f"User {user_id} deleted workflow instance {workflow_instance_id} ({workflow.spec.name})")


def admin_assign_task_to_user_without_checks(
    db: Session,
    task_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    assign_to_user_id: uuid.UUID,
    remove_roles: bool,
):

    require_workflow_admin_by_task_id(db=db, user_id=admin_user_id, task_id=task_id)

    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    user = repository.load_user(db=db, user_id=assign_to_user_id)
    if remove_roles:
        service_workflow.set_manually_assigned_roles(
            workflow=workflow,
            task_id=task_id,
            roles=set(),
        )
    service_workflow.assign_task_without_checks(
        workflow=workflow,
        task_id=task_id,
        user_id=user.id,
    )
    repository.store_workflow_instance(db=db, workflow=workflow)


def admin_unassign_task_without_checks(db: Session, admin_user_id: uuid.UUID, task_id: uuid.UUID):
    require_workflow_admin_by_task_id(db=db, user_id=admin_user_id, task_id=task_id)

    workflow = repository.load_workflow_instance_by_task_id(db=db, task_id=task_id, for_update=True)
    _require_definition_for_write(workflow.spec.name)
    service_workflow.unassign_task_without_checks(workflow=workflow, task_id=task_id)
    repository.store_workflow_instance(db=db, workflow=workflow)


def admin_get_task_states_per_workflow(db: Session, wf_name: str, admin_user_id: uuid.UUID) -> WorkflowStateResponse:
    admin = get_user(db=db, user_id=admin_user_id)
    allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=admin_user_id)
    response = views.admin_get_task_states_per_workflow(db=db, wf_name=wf_name, allowed_workflow_names=allowed_workflow_names)

    for task_state in response.tasks.values():
        task_state.title = service_i18n.translate_string(msgid=task_state.title, workflow_name=wf_name, locale=admin.locale)

    return response


def admin_get_statistics_graph_timestamps(db: Session, user_id: uuid.UUID) -> ReducedWorkflowInstanceResponse:
    """Completed instances for the graph, labelled with the current workflow title; the newest stored title if the definition is gone."""
    locale = repository.load_user(db=db, user_id=user_id).locale
    allowed_workflow_names = get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)
    instances = views.bff_admin_get_graph_workflow_instances(db=db, allowed_workflow_names=allowed_workflow_names)

    titles = {instance.name: instance.title for instance in instances.ITEMS}
    for name in titles:
        if workflow_providers.workflow_definition_available(name):
            titles[name] = service_workflow.get_workflow_title_cached(name, locale=locale)

    for instance in instances.ITEMS:
        instance.title = titles[instance.name]

    return instances


#### Number ranges (ADR 012) ####


def _number_range_visibility(db: Session, user_id: uuid.UUID) -> set[str] | None:
    """Workflow names whose number ranges the user may see; ``None`` = every range (global admin)."""
    if is_global_admin(db=db, user_id=user_id):
        return None
    return get_workflow_names_the_user_is_admin_for(db=db, user_id=user_id)


def bff_admin_get_number_ranges(db: Session, user_id: uuid.UUID) -> list[NumberRangeSummary]:
    return views.number_range_summaries(db=db, allowed_workflow_names=_number_range_visibility(db, user_id))


def bff_admin_get_number_range_allocations(
    db: Session,
    user_id: uuid.UUID,
    range_name: str,
    bff_table_request_params: BffTableQuerySchemaBase,
):
    descriptor = views.get_visible_number_range(range_name, _number_range_visibility(db, user_id))
    return views.number_range_allocations(db=db, model=descriptor.model_class, bff_table_request_params=bff_table_request_params)


def _open_page(db: Session, user_id: uuid.UUID, page_name: str) -> tuple[PageDescriptor, UserRepresentation]:
    """The page and the requesting user, if the user may open the page."""
    descriptor = page_registry.get(page_name)
    user = get_user(db, user_id)
    if not user.roles & set(descriptor.roles):
        raise PageNotFoundError(f"Page '{page_name}' is not open to the user")
    return descriptor, user


@contextmanager
def _discarding_changes(db: Session) -> Iterator[None]:
    """Roll back side effects of extension code during a read request."""
    savepoint = db.begin_nested()
    try:
        yield
    finally:
        savepoint.rollback()


def render_page(*, db: Session, user_id: uuid.UUID, page_name: str, values: Mapping[str, str]) -> PageResponse:
    """The page as a list of blocks. ``values`` are the inputs and selections from the address of the page."""
    descriptor, user = _open_page(db, user_id, page_name)
    page = Page(descriptor=descriptor, user=user, db=db, values=values)
    with _discarding_changes(db):
        descriptor.render(page)
        return PageResponse(
            name=descriptor.name,
            title=translate_label(descriptor.title, descriptor.catalog, user.locale) if descriptor.title else descriptor.name,
            blocks=page.blocks,
            time_zone=settings.time_zone,
        )


@contextmanager
def _read_page_source(db: Session, user_id: uuid.UUID, page_name: str, source_name: str) -> Iterator[UserRepresentation]:
    page, user = _open_page(db, user_id, page_name)
    page.require_source(source_name)
    with _discarding_changes(db):
        yield user


def list_page_records(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, query_params: QueryParams) -> RecordsResponse:
    """One page of the records of a source that the page declares."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.list_records(db=db, user=user, source_name=source_name, params=params, query_params=query_params)


def get_page_aggregate(
    *,
    db: Session,
    user_id: uuid.UUID,
    page_name: str,
    source_name: str,
    params: dict,
    measure: str,
    field: str | None = None,
    group_by: str | None = None,
    bucket: str | None = None,
) -> AggregateResponse:
    """A count, sum or average over the records of a source that the page declares."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.aggregate(db=db, user=user, source_name=source_name, params=params, measure=measure, field=field, group_by=group_by, bucket=bucket)


def export_page_records(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, query_params: QueryParams) -> tuple[str, str]:
    """The records of a source that the page declares as CSV, and a name for the file."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.export_records_csv(db=db, user=user, source_name=source_name, params=params, query_params=query_params)


def get_page_record_versions(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, key: str) -> VersionChainResponse:
    """The versions of a record of a data model that a declared source delivers to the user."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.record_versions(db=db, user=user, source_name=source_name, params=params, key=key)


def get_page_record_file(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, key: str, version: int, file_hash: str) -> FileContent:
    """A file that one version of such a record holds."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.load_record_file(db=db, user=user, source_name=source_name, params=params, key=key, version=version, file_hash=file_hash)


def start_page_record_action(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, key: str, action: str) -> uuid.UUID:
    """Start the follow-up workflow that a record of a declared source offers the user."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        target, seed = service_data_sources.record_action(db=db, user=user, source_name=source_name, params=params, key=key, action_key=action)
    return start_workflow(db=db, name=target, user_id=user.id, initial_task_data=seed, trusted_seed=True)


def get_page_task_form(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, instance_id: uuid.UUID, task_id: uuid.UUID) -> TaskFormResponse:
    """The read-only form of a completed user task of an instance that the source delivers."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        form = service_data_sources.source_task_form(db=db, user=user, source_name=source_name, params=params, instance_id=instance_id, task_id=task_id)
    return TaskFormResponse(task_id=str(form.task_id), title=form.title, jsonschema=form.jsonschema, uischema=form.uischema, data=form.data)


def get_page_task_form_file(*, db: Session, user_id: uuid.UUID, page_name: str, source_name: str, params: dict, instance_id: uuid.UUID, task_id: uuid.UUID, file_hash: str) -> FileContent:
    """A file of such a form."""
    with _read_page_source(db, user_id, page_name, source_name) as user:
        return service_data_sources.source_task_file(db=db, user=user, source_name=source_name, params=params, instance_id=instance_id, task_id=task_id, file_hash=file_hash)


def list_areas(*, db: Session, user_id: uuid.UUID) -> list[AreaResponse]:
    """The areas of the menu with the entries the user may use.

    A page needs one of its roles and a workflow must be startable by the user.
    An area without a visible entry is left out.

    An area also names its workflows: those it starts, whether or not the user
    may start them, since they may still have tasks in them, and those that the
    sources of its pages read, for the pages the user may open.
    """
    user = get_user(db, user_id)
    pages = {page.name: page for page in page_registry.all() if user.roles & set(page.roles)}
    startable = set(service_workflow.get_allowed_workflow_names_to_start(user))

    def entry_label(area: Area, entry: AreaEntry) -> str | None:
        """The label of the entry, or ``None`` if the user may not use what it leads to."""
        if entry.kind == "page":
            page = pages.get(entry.target)
            own = (translate_label(page.title, page.catalog, user.locale) if page.title else page.name) if page else None
        else:
            own = service_workflow.get_workflow_title_cached(entry.target, user.locale) if entry.target in startable else None
        if own is None:
            return None
        return translate_label(entry.label, area.catalog, user.locale) if entry.label else own

    def workflows_of(area: Area) -> list[str]:
        names: list[str] = []
        for entry in area.entries:
            if entry.kind == "workflow_start":
                names.append(entry.target)
            elif entry.kind == "page" and entry.target in pages:
                names += [workflow for source in pages[entry.target].sources for workflow in data_source_registry.get(source).workflows]
        # Each once, in the order of the entries.
        return list(dict.fromkeys(names))

    result: list[tuple[tuple, AreaResponse]] = []
    for area in area_registry.areas():
        entries = [AreaEntryResponse(kind=entry.kind, target=entry.target, label=label) for entry in area.entries if (label := entry_label(area, entry)) is not None]
        if entries:
            label = translate_label(area.label, area.catalog, user.locale) if area.label else None
            # Areas with an order come first, by it; the rest follow by name.
            result.append(((area.order is None, area.order or 0, (label or area.id).lower()), AreaResponse(id=area.id, label=label, entries=entries, workflows=workflows_of(area))))
    return [area for _, area in sorted(result, key=lambda ordered: ordered[0])]


def _require_projection_admin(db: Session, user_id: uuid.UUID, projection: str | None = None) -> None:
    if not is_global_admin(db, user_id):
        raise UserMayNotAdministrateThisWorkflowException("Projection administration requires wf-admin")
    if projection is not None:
        service_projections.projection_registry.get(projection)


def admin_list_projections(db: Session, user_id: uuid.UUID) -> list[ProjectionStatus]:
    _require_projection_admin(db, user_id)
    return service_projections.overview(db)


def admin_projection_failures(db: Session, user_id: uuid.UUID, projection: str, params: BffTableQuerySchemaBase) -> PaginatedData:
    _require_projection_admin(db, user_id, projection)
    return repository_projection.failures(db, projection, params)


def admin_projection_runs(db: Session, user_id: uuid.UUID, projection: str, params: BffTableQuerySchemaBase) -> PaginatedData:
    _require_projection_admin(db, user_id, projection)
    return repository_projection.runs(db, projection, params)


def admin_retry_projection(db: Session, user_id: uuid.UUID, projection: str, instance_id: uuid.UUID | None) -> int:
    _require_projection_admin(db, user_id, projection)
    return repository_projection.retry(db, projection, instance_id)


def admin_rebuild_projection(db: Session, user_id: uuid.UUID, projection: str) -> bool:
    _require_projection_admin(db, user_id, projection)
    return repository_projection.request_rebuild(db, projection)
