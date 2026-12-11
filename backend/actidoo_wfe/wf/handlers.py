# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import logging

from fastapi import Request
from sqlalchemy.orm import Session

import actidoo_wfe.wf.service_user as service_user
from actidoo_wfe.database import get_db_contextmanager
from actidoo_wfe.i18n import extract_primary_locale
from actidoo_wfe.wf import events
from actidoo_wfe.wf.cross_context.imports import (
    LoginStateSchema,
    get_claims,
    get_token_from_session,
    login_hook,
)
from actidoo_wfe.wf.mail import (
    send_task_became_erroneous_mail,
    send_task_ready_to_role_members_mail,
    send_user_assigned_to_task_mail,
)
from actidoo_wfe.wf.user_attributes import resolve_user_attributes_on_login

log = logging.getLogger(__name__)


@login_hook
def wf_on_login(request: Request, db: Session, login_state: LoginStateSchema):
    """This is called on every successful login. We UPSERT the WFEUser according to the user login information."""
    if login_state.can_access_wf and login_state.roles is not None:
        user = service_user.resolve_current_user(db, login_state, extract_primary_locale(request.headers.get("accept-language", "")))
        resolve_user_attributes_on_login(
            db=db,
            user=user,
            claims=get_claims(request),
            access_token=get_token_from_session(request),
        )
        service_user.assign_roles(
            db=db,
            user_id=user.id,
            role_names=login_state.roles,
        )


@events.event_handler(events.TaskReadyForUserNotificationEvent)
def handle_task_ready_for_user_notification(event: events.TaskReadyForUserNotificationEvent):
    with get_db_contextmanager() as db:
        send_user_assigned_to_task_mail(task_id=event.task_id, user_id=event.user_id, db=db)


@events.event_handler(events.TaskReadyForRoleNotificationEvent)
def handle_task_ready_for_role_notification(event: events.TaskReadyForRoleNotificationEvent):
    with get_db_contextmanager() as db:
        send_task_ready_to_role_members_mail(task_id=event.task_id, db=db)


@events.event_handler(events.TaskBecameErroneousEvent)
def handle_erroneous_task(event: events.TaskBecameErroneousEvent):
    with get_db_contextmanager() as db:
        send_task_became_erroneous_mail(task_id=event.task_id, db=db)
