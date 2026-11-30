# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""
This module contains most of our work around workflow instances:
Loading, Execution, User Assignment, Delegations to Form-Service,....

This module works on domain objects. There must not be any database involved here.
"""

import collections
import datetime
import logging
import traceback
import uuid
from copy import deepcopy
from dataclasses import dataclass
from functools import cache
from typing import Any, Generator, List, Literal

from pydantic import BaseModel, Field
from SpiffWorkflow.bpmn import BpmnEvent, BpmnWorkflow
from SpiffWorkflow.bpmn.parser.ProcessParser import ProcessParser
from SpiffWorkflow.bpmn.parser.ValidationException import ValidationException
from SpiffWorkflow.bpmn.specs.bpmn_task_spec import BpmnTaskSpec
from SpiffWorkflow.bpmn.specs.defaults import StartEvent
from SpiffWorkflow.bpmn.specs.event_definitions.timer import CycleTimerEventDefinition, DurationTimerEventDefinition, TimeDateEventDefinition, TimerEventDefinition
from SpiffWorkflow.bpmn.util.event import PendingBpmnEvent
from SpiffWorkflow.camunda.specs.event_definitions import MessageEventDefinition
from SpiffWorkflow.exceptions import TaskNotFoundException, WorkflowException
from SpiffWorkflow.task import Task, TaskFilter, TaskState

from actidoo_wfe.helpers.modules import env_from_module
from actidoo_wfe.helpers.string import boolean_or_string_list
from actidoo_wfe.helpers.time import dt_now_aware
from actidoo_wfe.settings import settings
from actidoo_wfe.testing.utils import in_test
from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf.constants import (
    DATA_KEY_CREATED_BY,
    DATA_KEY_WORKFLOW_INSTANCE_SUBTITLE,
    INTERNAL_DATA_KEY_ALLOW_UNASSIGN,
    INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER,
    INTERNAL_DATA_KEY_ASSIGNED_ROLES,
    INTERNAL_DATA_KEY_ASSIGNED_USER,
    INTERNAL_DATA_KEY_COMPLETED_BY_DELEGATE_USER,
    INTERNAL_DATA_KEY_COMPLETED_BY_USER,
    INTERNAL_DATA_KEY_DELEGATE_COMMENT,
    INTERNAL_DATA_KEY_STACKTRACE,
    ROW_ID_KEY,
    RetryOutcome,
)
from actidoo_wfe.wf.exceptions import (
    FormNotFoundException,
    TaskAlreadyAssignedToDifferentUserException,
    TaskCannotBeUnassignedException,
    TaskIsNotErroneousException,
)
from actidoo_wfe.wf.service_form import (
    get_options,
    get_options_detailed,
    get_row_id,
    index_rows_by_id,
    iter_dynamic_lists,
    use_row_id_matching,
    validate_task_data,
)
from actidoo_wfe.wf.spiff_customized import (
    get_parser,
    get_script_engine,
    get_serializer,
)
from actidoo_wfe.wf.types import (
    MessageEventDefinitionRepresentation,
    ReactJsonSchemaFormData,
    TimeEvent,
    UserRepresentation,
    UserTaskWithoutNestedAssignedUserRepresentation,
    TaskDeadlineRepresentation,
)

log = logging.getLogger(__name__)


def load_process_from_file(name: str):
    """Loads a process from files parses it and returns a BpmnWorkflow object"""
    try:
        parser = get_parser()
        folder = workflow_providers.get_workflow_directory(name)
        bpmn_files = [str(x.absolute()) for x in folder.glob("*.bpmn") if x.is_file()]
        dmn_files = [str(x.absolute()) for x in folder.glob("*.dmn") if x.is_file()]
        parser.add_bpmn_files(bpmn_files)
        if dmn_files:
            parser.add_dmn_files(dmn_files)

        top_level = parser.get_spec(name)  # This is where the real parsing is called in MyProcessParser._parse() of spiff_customized.py
        subprocesses = parser.get_subprocess_specs(name)
        workflow = BpmnWorkflow(
            top_level,
            subprocesses,
            script_engine=get_script_engine(workflow_name=name),
        )

        return workflow
    except ValidationException as error:
        log.error(f"load_process_from_file({name}): {type(error).__name__}: {error.args}, id={error.id}, name={error.name}, file = {error.file_name}")
        raise error


def start_process(name: str, created_by: UserRepresentation):
    """Loads a process from files, sets the creator and returns a BpmnWorkflow object"""

    workflow = load_process_from_file(name)

    workflow.set_data(**{DATA_KEY_CREATED_BY: str(created_by.id)})
    return workflow


def user_may_start_workflow(name: str, user: UserRepresentation):
    workflow_initiator_roles = get_initiator_property_cached(name=name)

    if workflow_initiator_roles is None:
        return True
    else:
        return workflow_initiator_roles is True or (isinstance(workflow_initiator_roles, list) and len(set(workflow_initiator_roles) & user.roles) > 0)


def restore(serialized_data: dict):
    """Restores a workflow from serialized data"""
    serializer = get_serializer()
    serializer.migrate(serialized_data)
    workflow = serializer.from_dict(serialized_data)
    workflow.script_engine = get_script_engine(workflow_name=workflow.spec.name)
    return workflow


def dump(workflow: BpmnWorkflow):
    """Serializes a workflow"""
    serializer = get_serializer()
    dct = serializer.to_dict(workflow)
    dct[serializer.VERSION_KEY] = serializer.VERSION  # type: ignore
    return dct
    # return json.dumps(dct, indent=2, separators=(", ", ": "))


def get_unfinished_tasks(workflow: BpmnWorkflow):
    return workflow.get_tasks(task_filter=TaskFilter(state=TaskState.NOT_FINISHED_MASK))


def get_faulty_tasks(workflow: BpmnWorkflow):
    # See comment in get_completed_usertasks(): for BPMN workflows, querying FINISHED-like states
    # via Spiff's task iterator can miss tasks inside subprocesses. We therefore scan all tasks
    # and filter explicitly.
    return [t for t in workflow.get_tasks() if t.has_state(TaskState.ERROR)]


def is_workflow_completed(workflow: BpmnWorkflow) -> bool:
    """Spiff counts an erroneous task as finished, so a process whose last step
    failed would pass as completed. It is not, unless it was cancelled or the
    process moved on past the failed task, e.g. through a terminate end event or
    an interrupting boundary event; then a child of the failed task is cancelled."""
    if not workflow.is_completed():
        return False
    if not workflow.success:
        return True
    return all(any(c.has_state(TaskState.CANCELLED) for c in t.children) for t in get_faulty_tasks(workflow))


def run_workflow(workflow: BpmnWorkflow):
    """Runs all possible tasks and finally auto-assigns if possible"""

    # TODO: This logic could be moved to application service, as we might want to persist after each step?!?

    result = True
    if not workflow.is_completed():
        engine_tasks = [t for t in workflow.get_tasks(task_filter=TaskFilter(state=TaskState.READY, manual=False))]
        while len(engine_tasks) > 0:
            for task in engine_tasks:
                set_stacktrace(
                    workflow=workflow,
                    task_id=task.id,
                    stacktrace=None,
                )  # reset stacktrace
                try:
                    success = task.run()
                    if not success:
                        result = False
                        task.error()
                        log.exception("task failed")  # TODO no error code is returned
                except Exception as error:  # WorkflowTaskException("Error evaluating expression '=optional_approver1 != null'")
                    log.exception(
                        f"{type(error).__name__}: {error.args}"
                    )  # TODO the exception/args is often very descriptive, but the information is not re-raised, only a bool gets return and the Exception info is lost....
                    result = False
                    task.error()
                    s_traceback = traceback.format_exc()
                    set_stacktrace(
                        workflow=workflow,
                        task_id=task.id,
                        stacktrace=s_traceback,
                    )
                    log.exception("task failed")  # TODO no error code is returned

            workflow.refresh_waiting_tasks()
            engine_tasks = [t for t in workflow.get_tasks(task_filter=TaskFilter(state=TaskState.READY, manual=False))]

    auto_assign_all_tasks_in_initiator_lane(workflow=workflow)
    cleanup_hidden_fields_for_ready_tasks(workflow=workflow)
    return result


def _merge_list_of_dicts_by_row_id(stored, upd_list):
    """Merge a dynamic list by row identity (ADR 010): result order and row
    existence follow the submission. Rows matched by ID are deep-merged so their
    stored, backend-owned values survive; rows with unknown or missing IDs are
    new and are never matched against stored data; stored rows whose ID is
    absent from the submission are deleted."""
    stored_by_id = index_rows_by_id(stored)

    result = []
    for new_value in upd_list:
        if not isinstance(new_value, collections.abc.Mapping):
            # Hidden lists bypass item-type validation; fail fast instead of
            # persisting junk that would crash downstream consumers later.
            raise TypeError(f"dynamic-list rows must be objects, got {type(new_value).__name__}")
        stored_item = stored_by_id.get(get_row_id(new_value))
        base = deepcopy(stored_item) if isinstance(stored_item, collections.abc.Mapping) else {}
        result.append(update(base, new_value))
    return result


def _merge_list_of_dicts_by_index(dest, k, v):
    """Index-aligned list merge for lists without row identity - lists a service
    task writes never carry one. Form dynamic lists do not reach this branch:
    their rows are stamped when the task is handed out, and a submission whose
    list carries no identity at all is rejected during validation."""
    if k not in dest or not isinstance(dest[k], list):  # in dest we may not have a list or some other type (see new_list or some_other_list_type_dict)
        dest[k] = [{}] * len(v)  # create an empty list with as many elements as v
    elif len(dest[k]) < len(v):
        dest[k].extend([{}] * (len(v) - len(dest[k])))  # if dest[k] is smaller extend it with a list of empty dicts to get the same size as v
    elif len(dest[k]) > len(v):
        del dest[k][-(len(dest[k]) - len(v)) :]  # if dest[k] is bigger then delete the last items
        # Index alignment cannot express which row was deleted and mixes neighbors
        # after a middle-row deletion - which is exactly why form rows carry an
        # identity and are never merged here.

    # now we have equally sized lists of the same type on both sides and can safely update each element of dest:
    assert len(v) == len(dest[k])

    for idx, new_value in enumerate(v):
        # We can't write
        #    update(dest[k][idx], new_value)
        #    or dest[k][idx] = update(dest[k][idx], new_value)
        # but we need a deepcopy, because otherwise update() insert 'new_value' into every index of 'dest[k]'
        # and not only at position 'idx'
        # This happens only if dest[k] was initialized with empty dicts: [{}]*len(v)
        tmp = deepcopy(dest[k][idx])
        dest[k][idx] = update(tmp, new_value)
        # update((dest[k])[idx], new_value)


def update(dest, upd):
    """A deep update function, which merges the contents of two dictionaries."""
    # we assume that d and u are dicts (or more general 'Mappings')
    try:
        for k, v in upd.items():
            if isinstance(v, collections.abc.Mapping):
                # if the new value is a Mapping too, let's do a simple recursion
                dest[k] = update(dest.get(k, {}), v)
            elif isinstance(v, list):
                # consider an empty list [] first:
                if len(v) == 0:
                    dest[k] = []
                    continue
                # if it's a list, it can be a list of dicts [{...}, {...}] or a list of strings ["..", ".."]
                # we only support lists of same types and therfore only check the first entry for its type
                if isinstance(v[0], collections.abc.Mapping):  # [{...}, {...}]
                    # ID matching requires IDs on BOTH sides: a stored list
                    # without IDs is pre-rollout data - index-matching it keeps
                    # its backend-owned values and the submitted IDs stick, so
                    # the very next submission matches by ID.
                    if use_row_id_matching(dest.get(k), v):
                        dest[k] = _merge_list_of_dicts_by_row_id(dest.get(k), v)
                    else:
                        _merge_list_of_dicts_by_index(dest, k, v)
                else:  # ["", ""] or any other list
                    # the list of strings in dest mus be overwritten with the exact list of v.
                    dest[k] = []
                    for new_value in v:
                        dest[k].append(new_value)
            else:
                dest[k] = v
        return dest
    except Exception as error:
        log.exception(f"{type(error).__name__}: {error.args}. Error in update:\n{dest} \n\n {upd}")
        raise error


def execute_user_task(
    workflow: BpmnWorkflow,
    user: UserRepresentation,
    task_id: uuid.UUID,
    cleaned_task_data: dict,
    acting_user_id: uuid.UUID | None = None,
    delegate_comment: str | None = None,
):
    """Runs a user task, afterwards proceeds with run_workflow"""
    task: Task = workflow.get_task_from_id(task_id)

    # Ensure the acting user is either the assignee or the delegate.
    assert is_assigned_to_task(workflow=workflow, task_id=task.id, user_id=user.id) or is_delegate_assigned_to_task(workflow=workflow, task_id=task.id, user_id=user.id)

    assigned_user_id = get_assigned_user(workflow=workflow, task_id=task.id)
    assigned_delegate_user_id = get_assigned_delegate_user(
        workflow=workflow,
        task_id=task.id,
    )
    # Prevent the principal from working while a different delegate is assigned.
    assert not (assigned_delegate_user_id is not None and assigned_user_id == user.id and assigned_delegate_user_id != user.id)

    form_spec = get_react_json_schema_form_data(task=task)

    # Deep-Update task.data with cleaned_task_data
    update(task.data, cleaned_task_data)

    # Rows the user just added carry the identity the frontend gave them; anything
    # else that is still id-less gets one here, so downstream tasks see stable
    # identities even for lists a service task wrote into the form.
    if form_spec is not None:
        stamp_missing_row_ids(form_spec.uischema, task.data)

    set_stacktrace(
        workflow=workflow,
        task_id=task_id,
        stacktrace=None,
    )  # reset stacktrace

    result = task.run()
    logging.debug(result)

    effective_principal_id = acting_user_id or user.id
    delegate_user_id = user.id if acting_user_id and acting_user_id != user.id else None
    task._set_internal_data(
        **{
            INTERNAL_DATA_KEY_COMPLETED_BY_USER: str(effective_principal_id),
            INTERNAL_DATA_KEY_COMPLETED_BY_DELEGATE_USER: str(delegate_user_id) if delegate_user_id else None,
            INTERNAL_DATA_KEY_DELEGATE_COMMENT: delegate_comment if delegate_user_id else None,
        },
    )

    # TODO: This logic could be moved to application service, as we might want to persist after each step?!?
    return run_workflow(workflow=workflow)


def get_completed_usertasks(workflow: BpmnWorkflow) -> list[Task]:
    """Returns the usertasks which are completed (and manual)"""
    # IMPORTANT: For BPMN workflows, SpiffWorkflow's BpmnTaskIterator deliberately does not
    # descend into completed subprocesses when filtering for FINISHED states (COMPLETED/ERROR/CANCELLED).
    # Completed user tasks inside Multi-Instance and CallActivity subprocesses would be skipped.
    # We therefore iterate all tasks (incl. subprocesses) and filter manually.
    tasks = workflow.get_tasks()
    return [t for t in tasks if t.task_spec.manual and t.has_state(TaskState.COMPLETED)]


def get_ready_and_waiting_usertasks(workflow: BpmnWorkflow) -> list[Task]:
    """Returns the usertasks which are ready or waiting (and manual)"""
    tasks = workflow.get_tasks(task_filter=TaskFilter(state=TaskState.READY | TaskState.WAITING))
    return [t for t in tasks if t.task_spec.manual]


def get_usertasks_for_user(
    workflow: BpmnWorkflow,
    user: UserRepresentation,
    state: Literal["ready", "completed"] | list[Literal["ready", "completed"]],
    delegation_targets: set[uuid.UUID] | None = None,
):
    tasks = []
    if "ready" in state:
        tasks = get_ready_and_waiting_usertasks(workflow=workflow)

    if "completed" in state:
        tasks.extend(get_completed_usertasks(workflow=workflow))

    available_tasks: list[UserTaskWithoutNestedAssignedUserRepresentation] = []
    for task in tasks:
        assigned_user_id = get_assigned_user(workflow=workflow, task_id=task.id)
        assigned_delegate_user_id = get_assigned_delegate_user(
            workflow=workflow,
            task_id=task.id,
        )
        completed_by_user_id = get_completed_by_user(
            workflow=workflow,
            task_id=task.id,
        )
        completed_by_delegate_user_id = get_completed_by_delegate_user(
            workflow=workflow,
            task_id=task.id,
        )
        delegate_comment = get_delegate_submit_comment(
            workflow=workflow,
            task_id=task.id,
        )
        assigned = user.id == assigned_user_id
        assigned_as_delegate = user.id == assigned_delegate_user_id
        task_roles = get_task_roles(workflow=workflow, task_id=task.id)
        lane_is_initiator = is_initiator_lane(
            workflow=workflow,
            lane_name=task.task_spec.lane,
        )
        created_by_id = get_created_by_id(workflow=workflow)

        delegate_target_access = delegation_targets is not None and assigned_user_id is not None and assigned_user_id in delegation_targets
        delegate_assignment_possible = delegate_target_access and task.has_state(TaskState.READY) and assigned_delegate_user_id is None

        completed_for_user = task.has_state(TaskState.COMPLETED) and (completed_by_user_id == user.id or completed_by_delegate_user_id == user.id)

        task_is_available_for_this_user = (
            assigned or len(task_roles & user.roles) > 0 or (lane_is_initiator and user.id == created_by_id) or assigned_as_delegate or delegate_target_access or completed_for_user
        )

        assigned_user_id = get_assigned_user(workflow=workflow, task_id=task.id)

        if task_is_available_for_this_user:
            formspec = get_react_json_schema_form_data(task=task)
            if formspec is None:
                pass
            else:
                available_tasks.append(
                    UserTaskWithoutNestedAssignedUserRepresentation(
                        name=task.task_spec.name,
                        title=task.task_spec.bpmn_name or task.task_spec.bpmn_id,
                        id=task.id,
                        lane=task.task_spec.lane,
                        lane_initiator=lane_is_initiator,
                        assigned_user_id=assigned_user_id,
                        assigned_to_me=assigned,
                        assigned_delegate_user_id=assigned_delegate_user_id,
                        assigned_to_me_as_delegate=assigned_as_delegate,
                        can_be_assigned_as_delegate=delegate_assignment_possible,
                        can_be_unassigned=can_be_unassigned(
                            workflow=workflow,
                            task_id=task.id,
                        ),
                        can_cancel_workflow=can_user_cancel_workflow(
                            workflow=workflow,
                            task_id=task.id,
                            user_id=user.id,
                        ),
                        can_delete_workflow=can_user_delete_workflow(
                            workflow=workflow,
                            task_id=task.id,
                            user_id=user.id,
                        ),
                        state_completed=task.has_state(TaskState.COMPLETED),
                        completed_by_user_id=completed_by_user_id,
                        completed_by_delegate_user_id=completed_by_delegate_user_id,
                        delegate_submit_comment=delegate_comment,
                        **formspec._asdict(),
                        data=get_task_data(task),
                    ),
                )
    available_tasks.reverse()
    return available_tasks


def get_waiting_events(workflow: BpmnWorkflow) -> List[MessageEventDefinitionRepresentation]:
    waiting_events: list[PendingBpmnEvent] = workflow.waiting_events()
    return [
        MessageEventDefinitionRepresentation(
            name=e.name,
            value=e.value,
            event_type=e.event_type,
        )
        for e in waiting_events
    ]


def send_event(workflow: BpmnWorkflow, name: str, payload: dict):
    # We need to construct the MessageEventDefinition class from the "camunda" package.
    # The "catches" check compares the classes (this event definition == event definition in bpmn file)

    bpmn_message = MessageEventDefinition(
        name=name,
        correlation_properties=[],
    )
    bpmn_event = BpmnEvent(
        event_definition=bpmn_message,
        payload={
            "payload": payload,
        },
    )

    # This overrides SpiffWorkflow.bpmn.workflow::send_event to check the message payload
    tasks = workflow.get_tasks(catches_event=bpmn_event, task_filter=TaskFilter(state=TaskState.WAITING))
    if len(tasks) == 0:
        raise WorkflowException(f"This process is not waiting for {bpmn_event.event_definition.name}")
    for task in tasks:
        task.task_spec.catch(task, bpmn_event)
        task.run()

    workflow.refresh_waiting_tasks()


def get_react_json_schema_form_data(task: Task):
    form_spec = getattr(task.task_spec, "form", None)
    return ReactJsonSchemaFormData(*form_spec) if form_spec else None


def get_task_data(task: Task) -> dict:
    return task.data


def _get_workflow_functions_env(workflow_name: str) -> dict[str, Any]:
    module_path = workflow_providers.get_workflow_module_path(workflow_name)
    if not module_path:
        return {}
    try:
        return env_from_module(module_path)
    except ImportError:
        log.debug("Workflow module '%s' could not be imported for workflow '%s'", module_path, workflow_name)
        return {}


def get_allowed_workflow_names_to_start(user: UserRepresentation) -> Generator[str, Any, None]:
    """Returns a list of all possible workflow names, the user may start"""
    for folder in workflow_providers.iter_workflow_directories():
        name = folder.name
        if name in settings.workflows or in_test() or "__ALL__" in settings.workflows:
            if user_may_start_workflow(name=name, user=user):
                yield name


def get_all_activated_workflow_names() -> Generator[str, Any, None]:
    """Returns a list of all activated workflow names"""
    for folder in workflow_providers.iter_workflow_directories():
        name = folder.name
        if name in settings.workflows or in_test() or "__ALL__" in settings.workflows:
            yield name


@cache
def get_workflow_title_cached(name: str, locale: str | None = None):
    assert name is not None and name != ""

    try:
        process = load_process_from_file(name=name)
        raw_title = process.spec.description
    except Exception:
        log.exception(f"Cannot get workflow title (description) for workflow {name}")
        return name

    if not locale or not raw_title:
        return raw_title

    # Lazy import: service_i18n imports providers, and we want to avoid touching
    # gettext loading on the hot path when callers do not pass a locale.
    from actidoo_wfe.wf import service_i18n

    try:
        return service_i18n.translate_string(msgid=raw_title, workflow_name=name, locale=locale)
    except Exception:
        log.exception(f"Cannot translate workflow title for workflow {name} (locale={locale})")
        return raw_title


@cache
def get_workflow_saved_minutes_per_instance_cached(name: str) -> int:
    assert name is not None and name != ""

    try:
        process = load_process_from_file(name=name)
        return process.spec.custom_props.get("statistics_saved_minutes", 10)
    except Exception:
        log.exception(f"Cannot get workflow custom property statistics_saved_minutes (statistics_saved_minutes) for workflow {name}")
        return 10


def _parse_optional_non_negative_int(raw: object, *, property_name: str, context: str) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        log.warning("%s has invalid custom property '%s': %r", context, property_name, raw)
        return None
    if value < 0:
        log.warning("%s has negative custom property '%s': %r", context, property_name, raw)
        return None
    return value


def _parse_task_deadline_thresholds_from_custom_props(custom_props: dict, *, context: str) -> tuple[int | None, int | None]:
    return (
        _parse_optional_non_negative_int(custom_props.get("urgency"), property_name="urgency", context=context),
        _parse_optional_non_negative_int(custom_props.get("critical"), property_name="critical", context=context),
    )


def get_task_deadline_thresholds(task: Task) -> tuple[int | None, int | None]:
    """Return user-task warning thresholds from BPMN custom properties.

    In Camunda Modeler add Zeebe custom properties to the user task:
    ``urgency`` and/or ``critical``. Values are interpreted as days after the
    task became ready (``WorkflowInstanceTask.created_at`` in read models).
    """
    return _parse_task_deadline_thresholds_from_custom_props(
        _get_custom_props(task) or {},
        context=f"Task '{task.task_spec.name}'",
    )


def get_task_deadline_times(task: Task, created_at: datetime.datetime) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """``(urgency_at, critical_at)`` of a task that just became ready, from the
    BPMN thresholds of the current definition. Stored on the task row so a later
    definition change does not move the deadlines of running tasks."""
    urgency_days, critical_days = get_task_deadline_thresholds(task)
    return (
        created_at + datetime.timedelta(days=urgency_days) if urgency_days is not None else None,
        created_at + datetime.timedelta(days=critical_days) if critical_days is not None else None,
    )


def highest_task_deadline(deadlines: list[TaskDeadlineRepresentation | None]) -> TaskDeadlineRepresentation | None:
    """The deadline that matters most in a list of task deadlines: the highest
    level, and among equals the one reached first."""
    candidates = [deadline for deadline in deadlines if deadline is not None]
    if not candidates:
        return None

    level_priority = {"normal": 0, "urgency": 1, "critical": 2}

    def _reference_timestamp(deadline: TaskDeadlineRepresentation) -> float:
        if deadline.level == "critical" and deadline.critical_at is not None:
            return deadline.critical_at.timestamp()
        if deadline.urgency_at is not None:
            return deadline.urgency_at.timestamp()
        if deadline.critical_at is not None:
            return deadline.critical_at.timestamp()
        return float("inf")

    return max(
        candidates,
        key=lambda deadline: (level_priority.get(deadline.level, 0), -_reference_timestamp(deadline)),
    )


def build_task_deadline(
    urgency_at: datetime.datetime | None,
    critical_at: datetime.datetime | None,
    now: datetime.datetime | None = None,
) -> TaskDeadlineRepresentation | None:
    """Deadline representation of a task row: its stored timestamps plus the
    level they have reached at ``now``."""
    if urgency_at is None and critical_at is None:
        return None

    # The timestamps are UTC either way: aware when read back through
    # UTCDateTime, naive before the row was flushed. Compare as aware UTC.
    def _aware(value: datetime.datetime | None) -> datetime.datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=datetime.timezone.utc)
        return value

    urgency_at, critical_at, now = _aware(urgency_at), _aware(critical_at), _aware(now) or dt_now_aware()
    level: Literal["normal", "urgency", "critical"] = "normal"
    if critical_at is not None and now >= critical_at:
        level = "critical"
    elif urgency_at is not None and now >= urgency_at:
        level = "urgency"

    return TaskDeadlineRepresentation(urgency_at=urgency_at, critical_at=critical_at, level=level)


@cache
def get_workflow_owner(name: str):
    """Fetches the value of the custom property 'wf-owner'.

    Args:
        name (str): The name of the workflow to load.

    Returns:
        str | None: The owner role of the workflow if defined, otherwise None.

    Raises:
        Exception: Logs an error if there is an issue loading the workflow.
    """
    assert name is not None and name != ""

    try:
        process = load_process_from_file(name=name)
        return process.spec.custom_props.get("wf-owner", None)
    except Exception:
        log.error(f"Cannot get workflow custom property wf-owner for workflow {name}")
        return None


@cache
def get_manual_start_cached(name: str) -> bool:
    """Whether users may start the workflow themselves.

    False when the process carries the custom property ``manual_start = false`` or
    when all its start events are message start events.
    """
    assert name is not None and name != ""

    try:
        process = load_process_from_file(name=name)
        if str(process.spec.custom_props.get("manual_start", "")).strip().lower() == "false":
            return False
        start_events = [spec for spec in process.spec.task_specs.values() if isinstance(spec, StartEvent)]
        return not start_events or any(not isinstance(spec.event_definition, MessageEventDefinition) for spec in start_events)
    except Exception:
        log.error(f"Cannot get workflow custom property manual_start for workflow {name}")
        return True


def get_wf_owner_role_to_workflow_mapping():
    """
    Generates a mapping of workflow owner roles to their corresponding workflow names.

    This function iterates through all activated workflow names and retrieves the owner role
    for each workflow. It constructs a dictionary where the keys are the workflow owner roles
    and the values are lists of workflow names associated with those roles.

    Returns:
        dict: A dictionary which maps workflow owner roles to lists of workflow names.
    """
    role_to_workflow_map = {}
    for wfname in get_all_activated_workflow_names():
        wf_owner_role = get_workflow_owner(wfname)
        if wf_owner_role is not None:
            role_to_workflow_map.setdefault(wf_owner_role, []).append(wfname)
    return role_to_workflow_map


@cache
def can_load_workflow(name):
    try:
        load_process_from_file(name=name)
    except Exception as error:
        log.error(f"load_process_from_file({name}): {type(error).__name__}: {error.args}. Raised in load_process_from_file({name})")
        return False
    else:
        return True


@cache
def get_initiator_property_cached(name: str) -> list[str] | bool | None:

    assert name is not None and name != ""

    try:
        workflow = load_process_from_file(name=name)
        lane_mapping = get_lane_mapping(workflow=workflow)
        return next((v.get("initiator") for k, v in lane_mapping.items() if v.get("initiator", None) is not None), None)
    except Exception as error:
        log.error(f"get_initiator_property_cached({name}): {type(error).__name__}: {error.args}")
        return False


def get_created_by_id(workflow: BpmnWorkflow) -> uuid.UUID | None:
    created_by = workflow.get_data(DATA_KEY_CREATED_BY)
    created_by = uuid.UUID(created_by) if created_by is not None else None
    return created_by


def get_subtitle(workflow: BpmnWorkflow) -> str | None:
    subtitle = workflow.get_data(DATA_KEY_WORKFLOW_INSTANCE_SUBTITLE)
    return subtitle


def get_assigned_user(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
) -> uuid.UUID | None:
    task: Task = workflow.get_task_from_id(task_id)
    assigned_user_id: str | None = task._get_internal_data(
        name=INTERNAL_DATA_KEY_ASSIGNED_USER,
        default=None,
    )
    assigned_user_uuid = uuid.UUID(assigned_user_id) if assigned_user_id is not None else None
    return assigned_user_uuid


def get_assigned_delegate_user(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
) -> uuid.UUID | None:
    task: Task = workflow.get_task_from_id(task_id)
    delegate_user_id: str | None = task._get_internal_data(
        name=INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER,
        default=None,
    )
    delegate_uuid = uuid.UUID(delegate_user_id) if delegate_user_id is not None else None
    return delegate_uuid


def is_assigned_to_task(workflow: BpmnWorkflow, task_id: uuid.UUID, user_id: uuid.UUID):
    """Returns whether a user is assigned to the task"""
    assigned_user_id = get_assigned_user(
        workflow=workflow,
        task_id=task_id,
    )
    return assigned_user_id == user_id


def is_task_completed(workflow: BpmnWorkflow, task_id: uuid.UUID) -> bool:
    """Returns whether the task is completed (domain helper for external callers)."""
    task = workflow.get_task_from_id(task_id=task_id)
    return task.has_state(TaskState.COMPLETED)


def is_delegate_assigned_to_task(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    user_id: uuid.UUID,
):
    delegate_user_id = get_assigned_delegate_user(workflow=workflow, task_id=task_id)
    return delegate_user_id == user_id


def get_completed_by_user(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
) -> uuid.UUID | None:
    task: Task = workflow.get_task_from_id(task_id)
    completed_by_id: str | None = task._get_internal_data(
        name=INTERNAL_DATA_KEY_COMPLETED_BY_USER,
        default=None,
    )
    return uuid.UUID(completed_by_id) if completed_by_id is not None else None


def get_completed_by_delegate_user(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
) -> uuid.UUID | None:
    task: Task = workflow.get_task_from_id(task_id)
    delegate_id: str | None = task._get_internal_data(
        name=INTERNAL_DATA_KEY_COMPLETED_BY_DELEGATE_USER,
        default=None,
    )
    return uuid.UUID(delegate_id) if delegate_id is not None else None


def get_delegate_submit_comment(workflow: BpmnWorkflow, task_id: uuid.UUID) -> str | None:
    task: Task = workflow.get_task_from_id(task_id)
    return task._get_internal_data(name=INTERNAL_DATA_KEY_DELEGATE_COMMENT, default=None)


def assign_task(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    user: UserRepresentation,
    delegate_user: UserRepresentation | None = None,
):
    """Assign a user to the task, optionally via a delegated actor"""

    # In the delegation case, the logged in user is the delegate_user and the principal-user is the user
    acting_user = delegate_user or user  # The acting user is the currently logged in one
    delegation_targets = {user.id} if delegate_user else None

    usertasks = get_usertasks_for_user(
        workflow=workflow,
        user=acting_user,
        state="ready",
        delegation_targets=delegation_targets,
    )

    task: UserTaskWithoutNestedAssignedUserRepresentation | None = next(
        (t for t in usertasks if t.id == task_id),
        None,
    )

    if task is None:
        raise TaskNotFoundException(
            message="A ready user task with the given id has not been found",
        )

    assigned_user_id = get_assigned_user(workflow=workflow, task_id=task.id)

    if assigned_user_id is not None and assigned_user_id != user.id:
        raise TaskAlreadyAssignedToDifferentUserException()

    workflow.get_task_from_id(task_id=task.id)._set_internal_data(
        **{
            INTERNAL_DATA_KEY_ASSIGNED_USER: str(user.id),
            INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER: (str(delegate_user.id) if delegate_user else None),
        },
    )


def assign_task_without_checks(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    user_id: uuid.UUID,
):
    """We want to assign a (future) task from a script and do not want to perform additional checks"""

    task: Task | None = next((t for t in workflow.get_tasks() if t.id == task_id), None)

    if task is None:
        raise TaskNotFoundException(
            message="A task with the given id has not been found",
        )

    workflow.get_task_from_id(task_id=task.id)._set_internal_data(
        **{
            INTERNAL_DATA_KEY_ASSIGNED_USER: str(user_id),
            INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER: None,
        },
    )


def unassign_delegate_from_task(workflow: BpmnWorkflow, task_id: uuid.UUID):
    task: Task = workflow.get_task_from_id(task_id)
    task._set_internal_data(**{INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER: None})


def set_allow_unassign(workflow: BpmnWorkflow, task_id: uuid.UUID):
    workflow.get_task_from_id(task_id=task_id)._set_internal_data(
        **{INTERNAL_DATA_KEY_ALLOW_UNASSIGN: True},
    )


def can_be_unassigned(workflow: BpmnWorkflow, task_id: uuid.UUID):
    task = workflow.get_task_from_id(task_id=task_id)
    if task.has_state(TaskState.COMPLETED):
        return False

    return task._get_internal_data(INTERNAL_DATA_KEY_ALLOW_UNASSIGN, False)


def _get_custom_props(task):
    custom_props = getattr(task.task_spec, "custom_props", {})
    return custom_props


def can_user_cancel_workflow(workflow: BpmnWorkflow, task_id: uuid.UUID, user_id: uuid.UUID):
    task = workflow.get_task_from_id(task_id=task_id)
    return (
        task is not None
        and task.has_state(TaskState.READY)
        and _get_custom_props(task).get("can_user_cancel_workflow", None) == "1"
        and is_assigned_to_task(workflow=workflow, task_id=task_id, user_id=user_id)
    )


def can_user_delete_workflow(workflow: BpmnWorkflow, task_id: uuid.UUID, user_id: uuid.UUID):
    task = workflow.get_task_from_id(task_id=task_id)
    return (
        task is not None
        and task.has_state(TaskState.READY)
        and _get_custom_props(task).get("can_user_delete_workflow", None) == "1"
        and is_assigned_to_task(workflow=workflow, task_id=task_id, user_id=user_id)
    )


def unassign_task(workflow: BpmnWorkflow, task_id: uuid.UUID):
    """Unassign a user from a task"""
    if can_be_unassigned(workflow=workflow, task_id=task_id):
        task: Task = workflow.get_task_from_id(task_id)
        task._set_internal_data(
            **{
                INTERNAL_DATA_KEY_ASSIGNED_USER: None,
                INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER: None,
            },
        )
    else:
        raise TaskCannotBeUnassignedException()


def unassign_task_without_checks(workflow: BpmnWorkflow, task_id: uuid.UUID):
    """Unassign a user from a task"""
    task: Task = workflow.get_task_from_id(task_id)
    task._set_internal_data(
        **{
            INTERNAL_DATA_KEY_ASSIGNED_USER: None,
            INTERNAL_DATA_KEY_ASSIGNED_DELEGATE_USER: None,
        },
    )


def is_initiator_lane(workflow: BpmnWorkflow, lane_name: str | None) -> bool:
    is_initiator_lane = False
    if lane_name is not None:
        lane_mapping = get_lane_mapping(workflow=workflow)
        initiator_property = lane_mapping.get(lane_name, {}).get("initiator", False)
        is_initiator_lane = initiator_property is not False and initiator_property is not None
    return is_initiator_lane


def get_manually_assigned_roles(task: Task) -> set[str] | None:
    roles = task._get_internal_data(INTERNAL_DATA_KEY_ASSIGNED_ROLES)
    if roles is not None:
        roles = set(roles)
    return roles


def set_manually_assigned_roles(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    roles: set[str],
) -> str | None:
    task = workflow.get_task_from_id(task_id)
    task._set_internal_data(**{INTERNAL_DATA_KEY_ASSIGNED_ROLES: list(roles)})


def get_task_roles(workflow: BpmnWorkflow, task_id: uuid.UUID) -> set[str]:
    task: Task = workflow.get_task_from_id(task_id=task_id)
    task_spec: BpmnTaskSpec = task.task_spec
    roles = set()
    manually_assigned_roles = get_manually_assigned_roles(task)
    if manually_assigned_roles is not None:
        roles: set[str] = set(manually_assigned_roles)
    elif task_spec.lane is not None:
        lane_mapping = get_lane_mapping(workflow=workflow)
        roles: set[str] = set(lane_mapping.get(task_spec.lane, {}).get("roles", set()))
    return roles


def auto_assign_all_tasks_in_initiator_lane(workflow: BpmnWorkflow):
    """Automatically assigns all possible open usertasks to the initiator"""
    tasks = get_ready_and_waiting_usertasks(workflow=workflow)
    for task in tasks:
        task_spec: BpmnTaskSpec = task.task_spec
        if is_initiator_lane(workflow=workflow, lane_name=task_spec.lane):
            created_by_id: uuid.UUID | None = get_created_by_id(workflow=workflow)
            if created_by_id:
                assign_task_without_checks(workflow=workflow, task_id=task.id, user_id=created_by_id)


def strip_hidden_field_values(
    workflow_name: str,
    form_spec: ReactJsonSchemaFormData,
    data: dict,
) -> dict:
    """Remove values of currently hidden (conditional-hide) fields, preserving everything else."""
    options_folder = workflow_providers.get_workflow_directory(workflow_name) / "options"
    functions_env = _get_workflow_functions_env(workflow_name)
    return validate_task_data(
        form=form_spec,
        task_data=data,
        options_folder=options_folder,
        functions_env=functions_env,
        preserve_unknown_fields=True,
        log_validation_errors=False,
    ).task_data


def stamp_missing_row_ids(uischema: dict, data) -> bool:
    """Stamp a ``ROW_ID_KEY`` onto every dynamic-list item that lacks one
    (ADR 010) and report whether anything was missing. Only form dynamic lists
    are touched - lists written by service tasks stay untouched, and no
    persisted schema knows the technical field."""
    stamped = False
    for _path, rows in iter_dynamic_lists(uischema, data):
        for row in rows:
            if isinstance(row, dict) and get_row_id(row) is None:
                row[ROW_ID_KEY] = str(uuid.uuid4())
                stamped = True
    return stamped


def stamp_missing_row_ids_for_ready_tasks(workflow: BpmnWorkflow) -> bool:
    """Give every open user task's dynamic-list rows an identity and report
    whether anything was missing. Runs when tasks are handed to the frontend: a
    form rendered from rows without identity makes the frontend mint its own
    IDs, and those cannot be matched against the stored rows on submit."""
    stamped = False
    for task in get_ready_and_waiting_usertasks(workflow=workflow):
        form_spec = get_react_json_schema_form_data(task=task)
        if form_spec is None:
            continue

        task_data = task.data
        if not isinstance(task_data, dict) or not task_data:
            continue

        stamped = stamp_missing_row_ids(form_spec.uischema, task_data) or stamped
    return stamped


def cleanup_hidden_fields_for_ready_tasks(workflow: BpmnWorkflow):
    """Ensure ready tasks do not expose values of currently hidden form fields,
    and lazily migrate their dynamic-list rows to carry row IDs."""

    tasks = get_ready_and_waiting_usertasks(workflow=workflow)
    for task in tasks:
        form_spec = get_react_json_schema_form_data(task=task)
        if form_spec is None:
            continue

        task_data = task.data
        if not isinstance(task_data, dict) or not task_data:
            continue

        cleaned = strip_hidden_field_values(workflow.spec.name, form_spec, task_data)
        task.data.clear()
        task.data.update(cleaned)
        stamp_missing_row_ids(form_spec.uischema, task.data)


class LaneMappingSchema(BaseModel):
    initiator: bool | list[str] | None = Field(default=None)
    roles: List[str] = Field(default_factory=list)
    notify_role_members: bool = Field(default=False)
    notify_role_members_max: int | None = Field(default=None)


def _parse_notify_role_members_max(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        raise Exception(f"'notify_role_members_max' must be an integer, got: {raw!r}")


def get_lane_mapping(workflow: BpmnWorkflow) -> dict[str, dict]:
    wflanes = workflow.spec.wflanes
    mapping = {}
    for lane in wflanes.values():
        custom_props = lane.get("custom_properties", {})

        # get "roles" extension property. If "roles" is missing we use "" as default value,
        # if user configured "roles", but left the entry empty we get None. We will treat this as error
        lane_config = custom_props.get("roles", "")
        if lane_config is None:
            raise Exception((f"'roles' configured, but left empty in lane {lane['id']}"))

        role_list = [r.strip() for r in lane_config.split(",")]  # create list of strings and strip all spaces
        role_list = [r for r in role_list if r != ""]  # remove empty-string entries, so it's either an empty list [] or list of non-empty strings

        notify_raw = custom_props.get("notify_role_members", None)
        notify_role_members = str(notify_raw).strip().lower() == "true" if notify_raw is not None else False

        mapping[lane["name"]] = LaneMappingSchema(
            roles=role_list,
            initiator=boolean_or_string_list(custom_props.get("initiator", None)),
            notify_role_members=notify_role_members,
            notify_role_members_max=_parse_notify_role_members_max(custom_props.get("notify_role_members_max")),
        ).model_dump()
    return mapping


def get_options_for_property(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    property_path: list[str | int],
    form_data: dict | None,
) -> list[tuple[str, str]]:
    options_folder = workflow_providers.get_workflow_directory(workflow.spec.name) / "options"
    functions_env = _get_workflow_functions_env(workflow.spec.name)
    task: Task = workflow.get_task_from_id(task_id)
    formdata = get_react_json_schema_form_data(task=task)
    if formdata is None:
        raise FormNotFoundException()
    jsonschema = formdata.jsonschema

    data = get_options(
        jsonschema=jsonschema,
        property_path=property_path,
        options_folder=options_folder,
        form_data=form_data,
        functions_env=functions_env,
    )

    return data


def get_options_detailed_for_property(
    workflow: BpmnWorkflow,
    task_id: uuid.UUID,
    property_path: list[str],
    form_data: dict | None,
) -> dict[str, dict[str, Any]]:
    options_folder = workflow_providers.get_workflow_directory(workflow.spec.name) / "options"
    functions_env = _get_workflow_functions_env(workflow.spec.name)
    task: Task = workflow.get_task_from_id(task_id)
    formdata = get_react_json_schema_form_data(task=task)
    if formdata is None:
        raise FormNotFoundException()

    data = get_options_detailed(
        jsonschema=formdata.jsonschema,
        property_path=property_path,
        options_folder=options_folder,
        form_data=form_data,
        functions_env=functions_env,
    )

    return data


def replace_task_data(workflow: BpmnWorkflow, task_id: uuid.UUID, task_data: dict):
    task: Task = workflow.get_task_from_id(task_id)
    task.data = task_data

    # Every write path stamps: replaced rows must not reach a form without
    # identity, exactly like rows arriving through a submission (ADR 010).
    form_spec = get_react_json_schema_form_data(task=task)
    if form_spec is not None and isinstance(task.data, dict):
        stamp_missing_row_ids(form_spec.uischema, task.data)


def execute_erroneous_task(workflow: BpmnWorkflow, task_id: uuid.UUID) -> RetryOutcome:
    """Runs a task, afterwards proceeds with run_workflow.

    The two ways this can fall short are told apart, because they mean
    different things to the administrator who pressed the button: the task
    itself failing again, or the task succeeding and a step behind it failing.
    """
    task: Task = workflow.get_task_from_id(task_id)
    if not task.has_state(TaskState.ERROR):
        raise TaskIsNotErroneousException()
    set_stacktrace(
        workflow=workflow,
        task_id=task_id,
        stacktrace=None,
    )  # reset stacktrace
    try:
        success = task.run()
    except Exception:
        # A service task catches its own errors and returns False. A script
        # task or a gateway with a broken condition raises instead. Both end
        # the same way here as they do in run_workflow: error state and a
        # fresh stack trace, stored with the request instead of rolled back.
        log.exception("retried task failed again")
        task.error()
        set_stacktrace(workflow=workflow, task_id=task_id, stacktrace=traceback.format_exc())
        return RetryOutcome.TASK_FAILED
    if not success or task.has_state(TaskState.ERROR):
        return RetryOutcome.TASK_FAILED
    if not run_workflow(workflow=workflow):
        return RetryOutcome.FOLLOW_UP_FAILED
    return RetryOutcome.COMPLETED


def get_stacktrace(workflow: BpmnWorkflow, task_id: uuid.UUID) -> str | None:
    task: Task = workflow.get_task_from_id(task_id)
    return task._get_internal_data(INTERNAL_DATA_KEY_STACKTRACE, None)


def set_stacktrace(workflow: BpmnWorkflow, task_id: uuid.UUID, stacktrace: str | None):
    task: Task = workflow.get_task_from_id(task_id)
    task._set_internal_data(**{INTERNAL_DATA_KEY_STACKTRACE: stacktrace})


def cancel_workflow(workflow: BpmnWorkflow):
    workflow.cancel()


def get_message_triggers(name: str) -> list[str]:
    """Load a process from files, parse it and return message names which can start this process"""
    parser = get_parser()
    folder = workflow_providers.get_workflow_directory(name)
    bpmn_files = [str(x.absolute()) for x in folder.glob("*.bpmn") if x.is_file()]
    dmn_files = [str(x.absolute()) for x in folder.glob("*.dmn") if x.is_file()]
    parser.add_bpmn_files(bpmn_files)
    if dmn_files:
        parser.add_dmn_files(dmn_files)

    process_parser: ProcessParser | None = parser.get_process_parser(name)
    message_names: list[str] = []

    if process_parser is not None and isinstance(process_parser, ProcessParser):
        message_names = process_parser.start_messages()

    return message_names


def get_workflows_to_trigger_by_start_message(message_name: str, user: UserRepresentation):
    workflow_names = []
    for workflow_name in get_allowed_workflow_names_to_start(user=user):
        messages = get_message_triggers(workflow_name)
        if message_name in messages:
            workflow_names.append(workflow_name)

    return workflow_names


def update_task_data(workflow: BpmnWorkflow, task_id: uuid.UUID, cleaned_task_data: dict):
    """Copies provided task_data directly to the task. This is used e.g. in the copy-workflow use-case."""
    update(workflow.tasks[task_id].data, cleaned_task_data)


# Domain outcome for a single processed time event
@dataclass(frozen=True)
class TimeEventResult:
    outcome: Literal["completed", "reschedule", "cancelled", "noop"]
    next_due: datetime.datetime | None = None
    remaining_cycles: int | None = None
    note: str | None = None


def _first_timer_def(task) -> TimerEventDefinition | None:
    ed = getattr(task.task_spec, "event_definition", None)
    if isinstance(ed, TimerEventDefinition):
        return ed
    return None


def process_single_time_event(workflow: BpmnWorkflow, wte_record: TimeEvent) -> TimeEventResult:
    """
    execute a single due time event inside 'workflow'.
    No database I/O here; caller persists workflow and timer record.
    """
    # Locate task
    task = next((t for t in workflow.get_tasks() if t.id == wte_record.timer_task_id), None)
    if task is None or task.state != TaskState.WAITING:
        return TimeEventResult(outcome="cancelled", note="Task not waiting or not found")

    ed = _first_timer_def(task)
    if ed is None:
        return TimeEventResult(outcome="cancelled", note="No timer definition")

    # One-shot timers (date/duration)
    if isinstance(ed, (TimeDateEventDefinition, DurationTimerEventDefinition)):
        fired = ed.has_fired(task)
        if not fired:
            # Not due anymore; scheduling will be recomputed by repository sync after store.
            return TimeEventResult(outcome="noop", note="Not due anymore")
        task.task_spec._update(task)
        run_workflow(workflow=workflow)
        return TimeEventResult(outcome="completed")

    # Cycle (non-interrupting)
    if isinstance(ed, CycleTimerEventDefinition):
        fired_any = False
        while ed.cycle_complete(task):
            ed.update_task(task)
            fired_any = True

        if fired_any:
            run_workflow(workflow=workflow)

        # Determine next occurrence (or completion) directly from internal data
        ev = task._get_internal_data("event_value")
        if not ev or (isinstance(ev.get("cycles"), int) and ev["cycles"] == 0):
            return TimeEventResult(outcome="completed")

        # Parse next ISO instant to UTC
        next_iso = ev.get("next")
        if not next_iso:
            return TimeEventResult(outcome="completed")
        next_due = datetime.datetime.fromisoformat(next_iso).astimezone(datetime.timezone.utc)
        remaining = int(ev.get("cycles", -1))
        return TimeEventResult(outcome="reschedule", next_due=next_due, remaining_cycles=remaining)

    # Fallback: avoid stuck records on unexpected types
    return TimeEventResult(outcome="completed", note="Unexpected timer type")
