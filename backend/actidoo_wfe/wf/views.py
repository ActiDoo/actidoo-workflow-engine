# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""
Read-Only queries which work directly on the database instead of domain objects
"""

import datetime
import uuid
from collections.abc import Sequence
from typing import Literal

from sqlalchemy import Row, Select, and_, false, func, null, or_, select, true
from sqlalchemy.orm import Session, aliased, contains_eager, defer, load_only, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from actidoo_wfe.helpers.bff_table import BFFTable, BffTableQuerySchemaBase, CursorBFFTable, PaginatedData
from actidoo_wfe.helpers.schema import CursorPaginatedDataSchema, PaginatedDataSchema
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.wf import service_i18n
from actidoo_wfe.wf.exceptions import DataModelForbiddenError, DataModelNotFoundError, TaskNotFoundException
from actidoo_wfe.wf.models import (
    NumberRangeMixin,
    WorkflowAttachment,
    WorkflowInstance,
    WorkflowInstanceTask,
    WorkflowInstanceTaskAttachment,
    WorkflowInstanceTaskRole,
    WorkflowMessageSubscription,
    WorkflowRole,
    WorkflowSpec,
    WorkflowUser,
    WorkflowUserDelegate,
    WorkflowUserRole,
    workflow_view_instances,
    workflow_view_user_tasks,
)
from actidoo_wfe.wf.providers import workflows_using_model
from actidoo_wfe.wf.registry_data_model import DataModelDescriptor, data_model_registry
from actidoo_wfe.wf.types import (
    CourseStep,
    MessageSubscriptionRepresentation,
    NumberRangeSummary,
    ReducedWorkflowInstanceResponse,
    ReducedWorkflowState,
    ScopeStatus,
    TaskDeadlineRepresentation,
    TaskState,
    UserRepresentation,
    WorkflowInstanceRepresentation,
    WorkflowInstanceState,
    WorkflowInstanceTaskAdminRepresentation,
    WorkflowInstanceWithoutTasksRepresentation,
    WorkflowStateResponse,
    WorkflowTaskState,
)


def _usertask_visibility_conditions(
    db: Session,
    user: WorkflowUser,
    state: Literal["ready", "completed"],
) -> list:
    """WHERE conditions on ``WorkflowInstanceTask`` deciding which tasks (and via
    them which instances) *user* may see in the given state.

    Single source of truth for the task-list visibility: the single-instance
    lookup reuses exactly these conditions, so a deep link can never reveal more
    than the list would.
    """
    user_id = user.id
    role_names = set([r.role.name for r in user.roles])
    now = dt_now_naive()
    delegate_principals_subquery = (
        select(WorkflowUserDelegate.principal_user_id)
        .where(
            WorkflowUserDelegate.delegate_user_id == user_id,
            or_(
                WorkflowUserDelegate.valid_until == null(),
                WorkflowUserDelegate.valid_until >= now,
            ),
        )
        .scalar_subquery()
    )

    sq_where = [
        WorkflowInstanceTask.manual == true(),
    ]

    if state == "ready":
        sq_where.append(WorkflowInstanceTask.state_ready == true())
        sq_where.append(
            or_(
                WorkflowInstanceTask.assigned_user == user,
                WorkflowInstanceTask.assigned_delegate_user_id == user_id,
                and_(
                    WorkflowInstanceTask.assigned_user_id.is_not(null()),
                    WorkflowInstanceTask.assigned_user_id.in_(delegate_principals_subquery),
                ),
                and_(
                    select(WorkflowInstanceTaskRole)
                    .where(
                        WorkflowInstanceTaskRole.workflow_instance_task_id == WorkflowInstanceTask.id,
                        WorkflowInstanceTaskRole.name.in_(role_names),
                    )
                    .exists(),
                    WorkflowInstanceTask.assigned_user == null(),
                ),
            ),
        )

    elif state == "completed":
        sq_where.append(WorkflowInstanceTask.state_completed == true())
        sq_where.append(
            or_(
                WorkflowInstanceTask.assigned_user == user,
                WorkflowInstanceTask.completed_by_user_id == user_id,
                WorkflowInstanceTask.completed_by_delegate_user_id == user_id,
            ),
        )

    return sq_where


def get_visible_workflow_instance(
    db: Session,
    user_id: uuid.UUID,
    workflow_instance_id: uuid.UUID,
) -> WorkflowInstance | None:
    """The single instance, iff the user may see it — as task participant (ready
    or completed scope of the task list) or as its initiator. ``None`` otherwise,
    identical for "does not exist": the caller must not become an existence
    oracle for foreign instance ids.
    """
    user: WorkflowUser = db.execute(
        select(WorkflowUser).where(WorkflowUser.id == user_id),
    ).scalar_one()

    def _participates(state: Literal["ready", "completed"]):
        return (
            select(WorkflowInstanceTask.id)
            .where(
                WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id,
                and_(*_usertask_visibility_conditions(db, user, state)),
            )
            .exists()
        )

    return db.execute(
        select(WorkflowInstance).where(
            WorkflowInstance.id == workflow_instance_id,
            or_(
                WorkflowInstance.created_by_id == user_id,
                _participates("ready"),
                _participates("completed"),
            ),
        ),
    ).scalar_one_or_none()


def _instance_list_loader_options():
    """Loader options for instance lists rendered as ``WorkflowInstanceRepresentation``.

    Eager-load exactly the relations the representation shows and defer the
    payload blobs it never touches: the tasks' form data/schemas and error
    stacktrace and the instance's workflow state would otherwise dominate the
    transfer of every list page. ``raiseload`` makes a future consumer that
    needs a deferred column fail loudly instead of silently re-introducing a
    per-row blob load.
    """
    inline_task_options = (
        defer(WorkflowInstanceTask.data, raiseload=True),
        defer(WorkflowInstanceTask.jsonschema, raiseload=True),
        defer(WorkflowInstanceTask.uischema, raiseload=True),
        defer(WorkflowInstanceTask.error_stacktrace, raiseload=True),
        selectinload(WorkflowInstanceTask.assigned_user),
        selectinload(WorkflowInstanceTask.assigned_delegate_user),
        selectinload(WorkflowInstanceTask.completed_by_user),
        selectinload(WorkflowInstanceTask.completed_by_delegate_user),
    )
    return (
        defer(WorkflowInstance.data, raiseload=True),
        defer(WorkflowInstance.lane_mapping, raiseload=True),
        selectinload(WorkflowInstance.active_tasks).options(*inline_task_options),
        selectinload(WorkflowInstance.completed_tasks).options(*inline_task_options),
        selectinload(WorkflowInstance.created_by),
        selectinload(WorkflowInstance.cancelled_by),
    )



def _task_deadline(task: WorkflowInstanceTask):
    return TaskDeadlineRepresentation.from_timestamps(urgency_at=task.urgency_at, critical_at=task.critical_at)


def _instance_representation(row: WorkflowInstance) -> WorkflowInstanceRepresentation:
    """``WorkflowInstanceRepresentation`` of a row whose active tasks are loaded,
    with the task deadlines and the instance's most pressing one filled in."""
    rep = WorkflowInstanceRepresentation.model_validate(row)
    for task_rep, task_row in zip(rep.active_tasks, row.active_tasks):
        task_rep.deadline = _task_deadline(task_row)
    rep.deadline = TaskDeadlineRepresentation.highest([t.deadline for t in rep.active_tasks])
    return rep


def bff_get_workflows_with_usertasks(
    db: Session,
    bff_table_request_params: BffTableQuerySchemaBase,
    user_id: uuid.UUID,
    state: Literal["ready", "completed"],
    workflow_names: set[str] | None = None,
):
    """The instances with tasks for the user. ``workflow_names`` narrows them to these workflows."""
    user: WorkflowUser = db.execute(
        select(WorkflowUser).where(WorkflowUser.id == user_id),
    ).scalar_one()

    sq_where = _usertask_visibility_conditions(db, user, state)

    q1 = (
        select(WorkflowInstanceTask.id.label("task_id"))
        .select_from(WorkflowInstance)
        .join(
            WorkflowInstanceTask,
            WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id,
        )
        .where(and_(*sq_where))
        .order_by(WorkflowInstance.id)
    )

    task_ids = {x for x in db.execute(q1).scalars()}

    sq = (
        select(WorkflowInstance.id)
        .distinct()
        .select_from(WorkflowInstance)
        .join(
            WorkflowInstanceTask,
            WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id,
        )
        .where(and_(*sq_where))
        .order_by(WorkflowInstance.id)
    )

    q = (
        select(WorkflowInstance)
        .options(*_instance_list_loader_options())
        .where(WorkflowInstance.id.in_(sq))
    )
    if workflow_names is not None:
        q = q.where(WorkflowInstance.name.in_(workflow_names))

    bff_table = CursorBFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=q,
        field_to_dbfield_map=dict(),
        cursor_sort=WorkflowInstance.created_at,
        cursor_id=WorkflowInstance.id,
    )

    paginated_data = bff_table.get_paginated_data()

    for row in paginated_data.items:
        filtered_active_tasks = [t for t in row.active_tasks if t.id in task_ids]
        filtered_completed_tasks = [t for t in row.completed_tasks if t.id in task_ids]

        set_committed_value(row, "active_tasks", filtered_active_tasks)
        set_committed_value(row, "completed_tasks", filtered_completed_tasks)

        db.expunge(row)

    res_representation = CursorPaginatedDataSchema(
        ITEMS=[_instance_representation(x) for x in paginated_data.items],
        NEXT_CURSOR=paginated_data.next_cursor,
    )

    return res_representation


def bff_user_get_initiated_workflows(
    db: Session,
    bff_table_request_params: BffTableQuerySchemaBase,
    user_id: uuid.UUID,
):
    user: WorkflowUser = db.execute(
        select(WorkflowUser).where(WorkflowUser.id == user_id),
    ).scalar_one()

    q = (
        select(WorkflowInstance)
        .options(*_instance_list_loader_options())
        .where(and_(WorkflowInstance.created_by == user))
    )

    # Create an instance of the BFFTable class which will handle the pagination and querying of workflow instances.
    # Pass the database session, request parameters, the query for workflow instances,
    # an empty dictionary for mapping field names to database fields,
    # and the default order by clause to sort the results by creation date in descending order.
    bff_table = BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=q,
        field_to_dbfield_map=dict(),
        default_order_by=WorkflowInstance.created_at.desc(),
    )

    paginated_data = bff_table.get_paginated_data()

    # Iterate through each workflow instance returned in the paginated data
    for row in paginated_data.items:
        # Filter atasks to include only those marked as manual
        filtered_active_tasks = [t for t in row.active_tasks if t.manual]
        filtered_completed_tasks = [t for t in row.completed_tasks if t.manual]

        # Commit the filtered lists of active and completed tasks back to the row object
        set_committed_value(row, "active_tasks", filtered_active_tasks)
        set_committed_value(row, "completed_tasks", filtered_completed_tasks)

        # Remove the row from the session to prevent it from being queried again
        db.expunge(row)

    res_representation = PaginatedDataSchema(
        ITEMS=[_instance_representation(x) for x in paginated_data.items],
        COUNT=paginated_data.count,
    )

    return res_representation


def bff_admin_get_all_tasks(db: Session, bff_table_request_params: BffTableQuerySchemaBase, allowed_workflow_names: set[str] = set()):
    AssignedUser = aliased(WorkflowUser)
    AssignedDelegateUser = aliased(WorkflowUser)
    TriggeredByUser = aliased(WorkflowUser)
    AssociatedWorkflow = aliased(WorkflowInstance)

    q = (
        select(WorkflowInstanceTask)
        .join(WorkflowInstanceTask.workflow_instance)
        .join(AssignedUser, WorkflowInstanceTask.assigned_user_id == AssignedUser.id, isouter=True)
        .join(AssignedDelegateUser, WorkflowInstanceTask.assigned_delegate_user_id == AssignedDelegateUser.id, isouter=True)
        .join(TriggeredByUser, WorkflowInstanceTask.triggered_by_id == TriggeredByUser.id, isouter=True)
        .join(AssociatedWorkflow, WorkflowInstanceTask.workflow_instance_id == AssociatedWorkflow.id, isouter=True)
        .options(
            # Keep the large payloads out of MySQL's sorted page; they are loaded
            # together for the finished page below.
            defer(WorkflowInstanceTask.data, raiseload=True),
            defer(WorkflowInstanceTask.jsonschema, raiseload=True),
            defer(WorkflowInstanceTask.uischema, raiseload=True),
            defer(WorkflowInstanceTask.error_stacktrace, raiseload=True),
            # The nested instance representation shows neither payload blob;
            # created_by is one of its required fields and would otherwise
            # lazy-load once per instance during validation.
            selectinload(WorkflowInstanceTask.workflow_instance).options(
                defer(WorkflowInstance.data, raiseload=True),
                defer(WorkflowInstance.lane_mapping, raiseload=True),
                selectinload(WorkflowInstance.created_by),
            ),
            contains_eager(WorkflowInstanceTask.assigned_user, alias=AssignedUser),
            contains_eager(WorkflowInstanceTask.assigned_delegate_user, alias=AssignedDelegateUser),
            contains_eager(WorkflowInstanceTask.triggered_by, alias=TriggeredByUser),
            selectinload(WorkflowInstanceTask.completed_by_user),
            selectinload(WorkflowInstanceTask.completed_by_delegate_user),
            selectinload(WorkflowInstanceTask.lane_roles),
        )
        .where(WorkflowInstance.name.in_(allowed_workflow_names))
    )

    bff_table = BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=q,
        field_to_dbfield_map={
            "workflow_instance___id": WorkflowInstanceTask.workflow_instance_id,
            "assigned_user___full_name": AssignedUser.full_name,
            "assigned_delegate_user___full_name": AssignedDelegateUser.full_name,
            "workflow_instance___title": AssociatedWorkflow.title,
            "workflow_instance___subtitle": AssociatedWorkflow.subtitle,
            "workflow_instance___is_completed": AssociatedWorkflow.is_completed,
        },
        default_order_by=[WorkflowInstanceTask.sort.desc()],
    )

    paginated_data = bff_table.get_paginated_data()

    if paginated_data.items:
        db.scalars(
            select(WorkflowInstanceTask)
            .options(
                load_only(
                    WorkflowInstanceTask.data,
                    WorkflowInstanceTask.jsonschema,
                    WorkflowInstanceTask.uischema,
                    WorkflowInstanceTask.error_stacktrace,
                ),
            )
            .where(WorkflowInstanceTask.id.in_([row.id for row in paginated_data.items])),
        ).all()

    for row in paginated_data.items:
        db.expunge(row)

    res_representation = PaginatedDataSchema(
        ITEMS=[
            WorkflowInstanceTaskAdminRepresentation.model_validate(
                dict(
                    x.__dict__,
                    lane_roles=[r.name for r in x.lane_roles],
                    workflow_instance=WorkflowInstanceWithoutTasksRepresentation.model_validate(
                        x.workflow_instance,
                    ),
                    deadline=_task_deadline(x),
                ),
            )
            for x in paginated_data.items
        ],
        COUNT=paginated_data.count,
    )

    return res_representation


def bff_admin_get_graph_workflow_instances(db: Session, allowed_workflow_names: set[str]) -> ReducedWorkflowInstanceResponse:
    completed_workflows = [
        ReducedWorkflowState(id=row[0], created_at=row[1], title=row[2], name=row[3])
        for row in db.query(WorkflowInstance.id, WorkflowInstance.created_at, WorkflowInstance.title, WorkflowInstance.name)
        .filter(
            WorkflowInstance.is_completed,
            WorkflowInstance.name.in_(allowed_workflow_names),
        )
        .order_by(WorkflowInstance.created_at)
    ]
    return ReducedWorkflowInstanceResponse(ITEMS=completed_workflows)


def bff_admin_get_all_workflow_instances(db: Session, bff_table_request_params: BffTableQuerySchemaBase, allowed_workflow_names: set[str] = set()):
    CreatedByUser = aliased(WorkflowUser)

    q = (
        select(WorkflowInstance)
        .join(CreatedByUser, WorkflowInstance.created_by_id == CreatedByUser.id, isouter=True)
        .options(*_instance_list_loader_options())
        .where(
            WorkflowInstance.name.in_(allowed_workflow_names),
        )
    )

    bff_table = BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=q,
        field_to_dbfield_map={
            "created_by___full_name": CreatedByUser.full_name,
        },
        default_order_by=WorkflowInstance.created_at.desc(),
    )

    paginated_data = bff_table.get_paginated_data()

    for row in paginated_data.items:
        db.expunge(row)

    res_representation = PaginatedDataSchema(
        ITEMS=[_instance_representation(x) for x in paginated_data.items],
        COUNT=paginated_data.count,
    )

    return res_representation


def admin_get_single_task(db: Session, task_id: uuid.UUID) -> WorkflowInstanceTaskAdminRepresentation:
    q = (
        select(WorkflowInstanceTask)
        .options(
            selectinload(WorkflowInstanceTask.workflow_instance),
            selectinload(WorkflowInstanceTask.assigned_user),
            selectinload(WorkflowInstanceTask.assigned_delegate_user),
            selectinload(WorkflowInstanceTask.completed_by_user),
            selectinload(WorkflowInstanceTask.completed_by_delegate_user),
            selectinload(WorkflowInstanceTask.triggered_by),
            selectinload(WorkflowInstanceTask.lane_roles),
        )
        .filter(
            WorkflowInstanceTask.id == task_id,
        )
    )

    task = db.execute(q).scalar()

    db.expunge(task)

    if task is None:
        raise TaskNotFoundException()

    return WorkflowInstanceTaskAdminRepresentation.model_validate(
        dict(
            task.__dict__,
            lane_roles=[r.name for r in task.lane_roles],
            workflow_instance=WorkflowInstanceWithoutTasksRepresentation.model_validate(
                task.workflow_instance,
            ),
            deadline=_task_deadline(task),
        ),
    )


def bff_admin_get_all_users(db: Session, bff_table_request_params: BffTableQuerySchemaBase):
    Role = aliased(WorkflowRole)

    q = (
        select(WorkflowUser)
        .distinct()
        .join(WorkflowUserRole, WorkflowUserRole.user_id == WorkflowUser.id, isouter=True)
        .join(Role, WorkflowUserRole.role_id == Role.id, isouter=True)
        .options(
            selectinload(WorkflowUser.roles).selectinload(WorkflowUserRole.role),
            selectinload(WorkflowUser.delegations_as_principal).selectinload(WorkflowUserDelegate.delegate),
        )
    )

    bff_table = BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=q,
        field_to_dbfield_map={
            "full_name": WorkflowUser.full_name,
            "roles": Role.name,
        },
        default_order_by=WorkflowUser.created_at.desc(),
    )

    paginated_data = bff_table.get_paginated_data()

    for row in paginated_data.items:
        db.expunge(row)

    return PaginatedDataSchema(
        ITEMS=[
            dict(
                id=x.id,
                username=x.username,
                email=x.email,
                first_name=x.first_name,
                last_name=x.last_name,
                full_name=x.full_name,
                is_service_user=x.is_service_user,
                created_at=x.created_at,
                roles=[r.role.name for r in x.roles],
            )
            for x in paginated_data.items
        ],
        COUNT=paginated_data.count,
    )


def admin_get_user_detail(db: Session, user_id: uuid.UUID):
    q = (
        select(WorkflowUser)
        .options(
            selectinload(WorkflowUser.roles).selectinload(WorkflowUserRole.role),
            selectinload(WorkflowUser.delegations_as_principal).selectinload(WorkflowUserDelegate.delegate),
        )
        .where(WorkflowUser.id == user_id)
    )

    user = db.execute(q).scalar_one_or_none()
    if user is None:
        raise ValueError("User not found")

    db.expunge(user)

    return dict(
        user=dict(
            id=user.id,
            username=user.username,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            full_name=user.full_name,
            is_service_user=user.is_service_user,
            created_at=user.created_at,
            roles=[r.role.name for r in user.roles],
        ),
        delegations=[
            dict(
                delegate=dict(
                    id=d.delegate.id,
                    full_name=d.delegate.full_name,
                    username=d.delegate.username,
                    email=d.delegate.email,
                ),
                valid_until=d.valid_until,
            )
            for d in user.delegations_as_principal
        ],
    )


def admin_get_task_states_per_workflow(db: Session, wf_name: str, allowed_workflow_names: set[str] = set()) -> WorkflowStateResponse:
    instances_with_tasks = (
        db.query(WorkflowInstance)
        .options(
            selectinload(WorkflowInstance.tasks),
        )
        .filter(
            WorkflowInstance.name == wf_name,
            WorkflowInstance.is_completed == False,
            WorkflowInstance.name.in_(allowed_workflow_names),
        )
        .all()
    )

    workflow_summary = {}

    for instance in instances_with_tasks:
        if instance.name not in workflow_summary:
            workflow_summary[instance.name] = {}

        for task in instance.tasks:
            if task.name not in workflow_summary[instance.name]:
                workflow_summary[instance.name][task.name] = TaskState(title=task.title, ready_counter=0, error_counter=0)

            if task.state_ready:
                workflow_summary[instance.name][task.name].ready_counter += 1
            elif task.state_error:
                workflow_summary[instance.name][task.name].error_counter += 1

    return WorkflowStateResponse(
        workflow_name=wf_name,
        tasks=workflow_summary.get(wf_name, {}),
    )


def get_workflow_spec(db: Session, name: str, version: int | None):

    q = (
        select(WorkflowSpec)
        .options(
            selectinload(WorkflowSpec.files),
        )
        .filter(
            WorkflowSpec.name == name,
        )
    )

    if version:
        q = q.filter(WorkflowSpec.version == version)
    else:
        q = q.order_by(WorkflowSpec.version.desc()).limit(1)

    spec = db.execute(q).scalar()

    db.expunge(spec)

    return spec


def get_workflows_with_usertasks(
    db: Session,
    user: WorkflowUser | UserRepresentation,
):
    user_id = user.id
    if isinstance(user, WorkflowUser):
        role_names = {r.role.name for r in user.roles}
    else:
        role_names = set(user.roles)

    sq_where = [
        WorkflowInstanceTask.manual == true(),
        WorkflowInstanceTask.state_ready == true(),
        or_(
            WorkflowInstanceTask.assigned_user_id == user_id,
            and_(
                select(WorkflowInstanceTaskRole)
                .where(
                    WorkflowInstanceTaskRole.workflow_instance_task_id == WorkflowInstanceTask.id,
                    WorkflowInstanceTaskRole.name.in_(role_names),
                )
                .exists(),
                WorkflowInstanceTask.assigned_user_id == null(),
            ),
        ),
    ]

    q1 = (
        select(WorkflowInstanceTask.id.label("task_id"))
        .select_from(WorkflowInstance)
        .join(
            WorkflowInstanceTask,
            WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id,
        )
        .where(and_(*sq_where))
        .order_by(WorkflowInstance.id)
    )

    task_ids = {x for x in db.execute(q1).scalars()}

    sq = (
        select(WorkflowInstance.id)
        .distinct()
        .select_from(WorkflowInstance)
        .join(
            WorkflowInstanceTask,
            WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id,
        )
        .where(and_(*sq_where))
        .order_by(WorkflowInstance.id)
    )

    q = (
        select(WorkflowInstance)
        .options(*_instance_list_loader_options())
        .where(WorkflowInstance.id.in_(sq))
    )

    q = q.order_by(WorkflowInstance.created_at.desc())
    items = list(db.execute(q).scalars())

    for row in items:
        filtered_active_tasks = [t for t in row.active_tasks if t.id in task_ids]
        filtered_completed_tasks = [t for t in row.completed_tasks if t.id in task_ids]

        set_committed_value(row, "active_tasks", filtered_active_tasks)
        set_committed_value(row, "completed_tasks", filtered_completed_tasks)

        db.expunge(row)

    return items


def get_workflow_by_instance_id(db: Session, workflow_instance_id: uuid.UUID):
    q = select(WorkflowInstance).filter(
        WorkflowInstance.id == workflow_instance_id,
    )

    workflow_instance = db.execute(q).scalar()

    resp = WorkflowInstanceWithoutTasksRepresentation.model_validate(workflow_instance)

    db.expunge(workflow_instance)

    return resp


def get_message_subscriptions_by_instance_id(db: Session, workflow_instance_id: uuid.UUID):
    existing_subscriptions = db.execute(
        select(WorkflowMessageSubscription)
        .join(WorkflowInstanceTask, WorkflowMessageSubscription.workflow_instance_task_id == WorkflowInstanceTask.id)
        .where(
            WorkflowInstanceTask.workflow_instance_id == workflow_instance_id,
        ),
    ).scalars()

    ret = []
    for x in existing_subscriptions:
        ret.append(MessageSubscriptionRepresentation.model_validate(x))
        db.expunge(x)

    return ret


def get_single_task(db: Session, task_id: uuid.UUID) -> WorkflowInstanceTask:
    q = (
        select(WorkflowInstanceTask)
        .options(
            selectinload(WorkflowInstanceTask.workflow_instance),
            selectinload(WorkflowInstanceTask.assigned_user).selectinload(WorkflowUser.roles).selectinload(WorkflowUserRole.role),
            selectinload(WorkflowInstanceTask.lane_roles),
        )
        .filter(
            WorkflowInstanceTask.id == task_id,
        )
    )

    task = db.execute(q).scalar()

    db.expunge(task)

    if task is None:
        raise TaskNotFoundException()

    return task


def get_erroneous_tasks(db: Session) -> list[WorkflowInstanceTask]:
    q = (
        select(WorkflowInstanceTask)
        .join(WorkflowInstance, WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id)
        .options(
            selectinload(WorkflowInstanceTask.workflow_instance),
        )
        .where(
            WorkflowInstanceTask.state_error == true(),
            WorkflowInstance.is_completed == false(),
        )
        .order_by(WorkflowInstance.name, WorkflowInstanceTask.created_at)
    )

    return list(db.execute(q).scalars())


def get_workflow_statistics(db: Session, workflow_name: str):
    active_instances = db.execute(
        select(func.count())
        .select_from(WorkflowInstance)
        .where(
            and_(
                WorkflowInstance.name == workflow_name,
                WorkflowInstance.is_completed == false(),
            )
        ),
    ).scalar_one()

    completed_instances = db.execute(
        select(func.count())
        .select_from(WorkflowInstance)
        .where(
            and_(
                WorkflowInstance.name == workflow_name,
                WorkflowInstance.is_completed == true(),
            )
        ),
    ).scalar_one()

    started_instance_last_60_days = db.execute(
        select(func.count())
        .select_from(WorkflowInstance)
        .where(
            and_(
                WorkflowInstance.name == workflow_name,
                WorkflowInstance.created_at >= (dt_now_naive().replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=60)),
            )
        ),
    ).scalar_one()

    return {
        "active_instances": active_instances,
        "completed_instances": completed_instances,
        "estimated_instances_per_year": started_instance_last_60_days * 6,
    }


def get_distinct_workflow_names_from_db(db: Session):
    q = select(WorkflowInstance.name).distinct()

    return {name for name in db.execute(q).scalars()}


def participant_instance_ids(user: UserRepresentation) -> Select:
    """A select of the ids of the workflow instances the user takes part in.

    The user started the instance, a task of it is assigned to the user or to
    them as a delegate, or the user holds a role of a lane that has a task of it.
    """
    user_role_names = select(WorkflowRole.name).join(WorkflowUserRole, WorkflowRole.id == WorkflowUserRole.role_id).where(WorkflowUserRole.user_id == user.id)
    return (
        select(WorkflowInstance.id)
        .distinct()
        .outerjoin(WorkflowInstanceTask, WorkflowInstanceTask.workflow_instance_id == WorkflowInstance.id)
        .outerjoin(WorkflowInstanceTaskRole, WorkflowInstanceTaskRole.workflow_instance_task_id == WorkflowInstanceTask.id)
        .where(
            or_(
                WorkflowInstance.created_by_id == user.id,
                WorkflowInstanceTask.assigned_user_id == user.id,
                WorkflowInstanceTask.assigned_delegate_user_id == user.id,
                WorkflowInstanceTaskRole.name.in_(user_role_names),
            ),
        )
    )


def following_instance_ids(db: Session, workflow_name: str, after: uuid.UUID | None, limit: int) -> Sequence[uuid.UUID]:
    instances = workflow_view_instances.c
    query = select(instances.id).where(instances.workflow_name == workflow_name).order_by(instances.id).limit(limit)
    if after is not None:
        query = query.where(instances.id > after)
    return db.scalars(query).all()


def load_instance_state(db: Session, instance_id: uuid.UUID) -> WorkflowInstanceState | None:
    """The state of the instance as the workflow views show it, with its data and the tasks it reached.

    ``None`` if there is no such instance. The instance is read before its tasks.
    Under a store that commits in between, the tasks can only be newer than the
    revision read here, never older.
    """
    view = workflow_view_instances
    instance = db.execute(select(view, WorkflowInstance.data.label("stored")).join(WorkflowInstance, WorkflowInstance.id == view.c.id).where(view.c.id == instance_id)).mappings().first()
    if instance is None:
        return None

    task, assigned_user, completed_by = WorkflowInstanceTask, aliased(WorkflowUser), aliased(WorkflowUser)
    reached = (
        select(task, assigned_user.full_name, completed_by.full_name)
        .outerjoin(assigned_user, assigned_user.id == task.assigned_user_id)
        .outerjoin(completed_by, completed_by.id == task.completed_by_user_id)
        .where(
            task.workflow_instance_id == instance_id,
            # A task that was only predicted is in none of these states and never became ready.
            or_(task.state_ready, task.state_completed, task.state_error, task.ready_at.is_not(None)),
        )
        .order_by(task.sort)
    )
    tasks = tuple(
        WorkflowTaskState(
            id=row.id,
            task_name=row.name,
            title=row.title,
            lane=row.lane,
            position=row.sort,
            status="ready" if row.state_ready else "completed" if row.state_completed else "error" if row.state_error else "cancelled",
            is_user_task=row.manual,
            ready_at=row.ready_at,
            completed_at=row.completed_at,
            assigned_user_id=row.assigned_user_id,
            assigned_user_name=assigned_user_name,
            assigned_delegate_user_id=row.assigned_delegate_user_id,
            completed_by_user_id=row.completed_by_user_id,
            completed_by_user_name=completed_by_user_name,
            completed_by_delegate_user_id=row.completed_by_delegate_user_id,
            data=row.data or {},
        )
        for row, assigned_user_name, completed_by_user_name in db.execute(reached)
    )
    described = {column.name: instance[column.name] for column in view.c}
    # The workflow is stored as Spiff serialized it; its data sits under "data".
    return WorkflowInstanceState(**described, data=(instance["stored"] or {}).get("data") or {}, tasks=tasks)


_OPEN = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)


def _course_order(began: datetime.datetime | None, ended: datetime.datetime | None, position: int) -> tuple:
    """Sorts steps by when they began, then by when they ended; open steps come last.

    A task that became ready before this was recorded counts from its end. The
    position decides among steps of the same second.
    """
    return (began or ended or _OPEN, ended or _OPEN, position)


def get_course_of_instance(db: Session, workflow_instance_id: uuid.UUID, locale: str | None) -> list[CourseStep]:
    """The steps a workflow instance went through, in the order of time.

    The user tasks the instance reached, and the technical steps that failed. A
    failed step carries its title, never the error itself.
    """
    workflow_name = db.scalar(select(WorkflowInstance.name).where(WorkflowInstance.id == workflow_instance_id))
    if workflow_name is None:
        return []

    def translated(msgid: str | None) -> str | None:
        return service_i18n.translate_string(msgid=msgid, workflow_name=workflow_name, locale=locale) if msgid else None

    user_tasks = workflow_view_user_tasks
    steps = [
        (
            _course_order(row["ready_at"], row["completed_at"], row["position"]),
            CourseStep(
                task_id=row["id"],
                title=translated(row["title"]) or row["task_name"],
                lane=translated(row["lane"]),
                status=row["status"],
                is_user_task=True,
                ready_at=row["ready_at"],
                completed_at=row["completed_at"],
                assigned_user_name=row["assigned_user_name"],
                completed_by_user_name=row["completed_by_user_name"],
            ),
        )
        for row in db.execute(select(user_tasks).where(user_tasks.c.workflow_instance_id == workflow_instance_id)).mappings()
    ]
    task = WorkflowInstanceTask
    failed_steps = select(task.id, task.title, task.name, task.lane, task.error_at, task.sort).where(
        task.workflow_instance_id == workflow_instance_id,
        task.manual.is_(False),
        task.state_error,
    )
    steps += [
        (
            _course_order(row["error_at"], row["error_at"], row["sort"]),
            CourseStep(task_id=row["id"], title=translated(row["title"]) or row["name"], lane=translated(row["lane"]), status="error", is_user_task=False),
        )
        for row in db.execute(failed_steps).mappings()
    ]
    return [step for _, step in sorted(steps, key=lambda ordered: ordered[0])]


def get_completed_task_form_row(db: Session, workflow_instance_id: uuid.UUID, task_id: uuid.UUID) -> Row | None:
    """Read the stored schemas and submission of a completed user task in this instance."""
    task = WorkflowInstanceTask
    return db.execute(
        select(task.title, task.name, task.jsonschema, task.uischema, task.data, WorkflowInstance.name.label("workflow_name"))
        .join(WorkflowInstance, WorkflowInstance.id == task.workflow_instance_id)
        .where(task.id == task_id, task.workflow_instance_id == workflow_instance_id, task.manual, task.state_completed),
    ).first()


def get_instance_task_attachment(db: Session, workflow_instance_id: uuid.UUID, file_hash: str) -> WorkflowAttachment | None:
    """Find a task attachment referenced in this workflow instance, including an earlier task's uploads."""
    return db.scalar(
        select(WorkflowAttachment)
        .join(WorkflowInstanceTaskAttachment, WorkflowInstanceTaskAttachment.workflow_attachment_id == WorkflowAttachment.id)
        .join(WorkflowInstanceTask, WorkflowInstanceTask.id == WorkflowInstanceTaskAttachment.workflow_instance_task_id)
        .where(WorkflowInstanceTask.workflow_instance_id == workflow_instance_id, WorkflowAttachment.hash == file_hash)
        .limit(1)
    )


def registered_number_ranges() -> list[DataModelDescriptor]:
    return sorted(
        (d for d in data_model_registry.list_models() if issubclass(d.model_class, NumberRangeMixin)),
        key=lambda d: d.name,
    )


def _number_range_is_visible(descriptor: DataModelDescriptor, allowed_workflow_names: set[str] | None) -> bool:
    if allowed_workflow_names is None:
        return True
    return bool(allowed_workflow_names & set(workflows_using_model(descriptor.name)))


def get_visible_number_range(range_name: str, allowed_workflow_names: set[str] | None) -> DataModelDescriptor:
    """Raises ``DataModelNotFoundError`` for an unknown or non-range name, ``DataModelForbiddenError`` when hidden."""
    descriptor = data_model_registry.get(range_name)
    if not issubclass(descriptor.model_class, NumberRangeMixin):
        raise DataModelNotFoundError(f"Data model '{range_name}' is not a number range.")
    if not _number_range_is_visible(descriptor, allowed_workflow_names):
        raise DataModelForbiddenError(f"User may not view number range '{range_name}'.")
    return descriptor


def scope_statuses(db: Session, model: type) -> list[ScopeStatus]:
    aggregates = db.execute(
        select(model.scope_key, func.count(), func.max(model.value), func.max(model.created_at))
        .group_by(model.scope_key)
        .order_by(model.scope_key),
    ).all()
    statuses = []
    for scope_key, count, highest, last_issued_at in aggregates:
        last_formatted = db.scalar(select(model.formatted).where(model.scope_key == scope_key, model.value == highest))
        statuses.append(ScopeStatus(scope_key, count, highest, last_formatted or "", last_issued_at))
    return statuses


def number_range_summaries(db: Session, allowed_workflow_names: set[str] | None) -> list[NumberRangeSummary]:
    return [
        NumberRangeSummary(
            name=d.name,
            table=d.model_class.__tablename__,
            workflows=sorted(workflows_using_model(d.name)),
            scopes=scope_statuses(db, d.model_class),
        )
        for d in registered_number_ranges()
        if _number_range_is_visible(d, allowed_workflow_names)
    ]


def number_range_allocations(db: Session, model: type, bff_table_request_params: BffTableQuerySchemaBase) -> PaginatedData:
    """The allocation log of one range as a BFF table page, newest number first by default."""
    return BFFTable(
        db=db,
        request_params=bff_table_request_params,
        query=select(model),
        field_to_dbfield_map={},
        default_order_by=[model.scope_key, model.value.desc()],
    ).get_paginated_data()
