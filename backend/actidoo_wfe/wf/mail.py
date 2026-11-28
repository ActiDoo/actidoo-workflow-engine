# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import logging
import uuid
from collections.abc import Sequence

import pytz
from babel import Locale
from babel.dates import format_date
from mako.lookup import TemplateLookup
from markupsafe import Markup
from sqlalchemy import false, func, select
from sqlalchemy.orm import Session

from actidoo_wfe.async_scheduling import TaskRetryPolicy, enqueue_task, register_task
from actidoo_wfe.constants import CRON_TIMEZONE
from actidoo_wfe.helpers import mail
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.i18n import make_translator
from actidoo_wfe.settings import settings
from actidoo_wfe.wf import events, service_i18n
from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf.constants import MAIL_TEMPLATE_DIR
from actidoo_wfe.wf.models import WorkflowInstanceTask, WorkflowInstanceTaskRole, WorkflowRole, WorkflowUser, WorkflowUserRole
from actidoo_wfe.wf.service_user import get_all_users, get_users_of_role
from actidoo_wfe.wf.service_workflow import get_wf_owner_role_to_workflow_mapping, get_workflow_owner
from actidoo_wfe.wf.views import get_erroneous_tasks, get_workflows_with_usertasks

log = logging.getLogger(__name__)

DEFAULT_NOTIFY_ROLE_MEMBERS_MAX = 20


def _generate_instance_url(workflow_instance_id):
    return Markup(settings.frontend_base_url.rstrip("/") + "/tasks/open/" + str(workflow_instance_id))


def _generate_workflow_instance_admin_url(workflow_instance_id):
    return Markup(settings.frontend_base_url.rstrip("/") + "/admin/all-workflows/" + str(workflow_instance_id))


def _translated_instance_title(task: WorkflowInstanceTask, locale: str) -> str:
    raw = task.workflow_instance.title or task.workflow_instance.name
    if not task.workflow_instance.title:
        return raw
    return service_i18n.translate_string(
        msgid=task.workflow_instance.title,
        workflow_name=task.workflow_instance.name,
        locale=locale,
    )


def _translated_task_title(task: WorkflowInstanceTask, locale: str) -> str:
    if not task.title:
        return task.title
    return service_i18n.translate_string(
        msgid=task.title,
        workflow_name=task.workflow_instance.name,
        locale=locale,
    )


def _build_signature_block() -> str:
    """Return the signature block (with a "--" separator) or empty string if none is configured.

    The signature is plain text from settings.email_signature; deployments can put a
    multi-line, multi-language farewell there and it is rendered as-is — no translation.
    """
    sig = (settings.email_signature or "").strip()
    if not sig:
        return ""
    # "-- " (dash-dash-space) is the RFC 3676 signature delimiter mail clients detect.
    return f"\n\n-- \n{sig}\n"


def _format_error_date(error_at, locale: str) -> str:
    aware = error_at if error_at.tzinfo else pytz.utc.localize(error_at)
    local_dt = aware.astimezone(pytz.timezone(CRON_TIMEZONE))
    try:
        return format_date(local_dt.date(), format="medium", locale=Locale.parse(locale, sep="-"))
    except Exception:
        return local_dt.date().isoformat()


def compile_email_template(template: str, params: dict, locale: str | None = None, template_dir=MAIL_TEMPLATE_DIR) -> str:
    mylookup = TemplateLookup(directories=[template_dir], strict_undefined=True)
    mytemplate = mylookup.get_template(template)
    try:
        return mytemplate.render_unicode(
            **dict(
                params,
                generate_instance_url=_generate_instance_url,
                generate_workflow_instance_admin_url=_generate_workflow_instance_admin_url,
                signature_block=_build_signature_block(),
                _=make_translator(locale),
            )
        )  # type: ignore
    except NameError as e:
        log.exception(f"{str(e)}, {template}")
        raise e


def send_personal_status_mail(db: Session):
    users = get_all_users(db)
    num_mails_sent = 0

    for user in users:
        wf_instances = get_workflows_with_usertasks(db=db, user=user)
        # Skip instances whose workflow definition has been removed from any provider —
        # they should not be advertised in reminder mails (treated like cancelled).
        wf_instances = [w for w in wf_instances if workflow_providers.workflow_definition_available(w.name)]

        assigned_to_me = [x for x in wf_instances if any(t.assigned_user_id == user.id for t in x.active_tasks)]
        assigned_by_role = [x for x in wf_instances if not all(t.assigned_user_id is not None for t in x.active_tasks)]

        if (len(assigned_to_me) > 0 or len(assigned_by_role) > 0) and user.email:
            locale = user.locale
            _ = make_translator(locale)


            # Pre-translate instance + task titles per workflow so the template renders them already localized.
            def _translate_instance(instance):
                instance.title = service_i18n.translate_string(
                    msgid=instance.title or instance.name,
                    workflow_name=instance.name,
                    locale=locale,
                )
                for t in instance.active_tasks + instance.completed_tasks:
                    if t.title:
                        t.title = service_i18n.translate_string(
                            msgid=t.title,
                            workflow_name=instance.name,
                            locale=locale,
                        )
                return instance

            assigned_to_me_t = [_translate_instance(x) for x in assigned_to_me]
            assigned_by_role_t = [_translate_instance(x) for x in assigned_by_role]

            text = compile_email_template(
                template="personal_status_mail.mako",
                params={
                    "user": user,
                    "assigned_to_me": assigned_to_me_t,
                    "not_assigned": assigned_by_role_t,
                },
                locale=locale,
            )

            subject = _("{n_assigned} assigned tasks / {n_available} available tasks").format(
                n_assigned=len(assigned_to_me),
                n_available=len(assigned_by_role),
            )

            mail.send_text_mail(
                subject=subject,
                content=text,
                recipient_or_recipients_list=user.email,
                attachments=dict(),
            )
            num_mails_sent += 1

    log.info(f"Sent personal_status_mail to {num_mails_sent} users")

    return num_mails_sent


NOTIFICATION_TASK = "wf.send_notification_mail"
NOTIFICATION_RETRY = TaskRetryPolicy(retry_delay_seconds=600, max_retries=1, retry_on=(mail.TemporaryMailFailure,))


def _queue_notification(db: Session, task_id: uuid.UUID, template: str, recipient: str, **details):
    enqueue_task(
        db,
        task_name=NOTIFICATION_TASK,
        key_concurrent=task_id.hex,
        params={"task_id": str(task_id), "template": template, "recipient": recipient, **details},
    )


@events.transactional_event_handler(events.TaskReadyForUserNotificationEvent)
def queue_assigned_mail(db: Session, event: events.TaskReadyForUserNotificationEvent):
    _queue_notification(db, event.task_id, "user_assigned_to_task", str(event.user_id))


def _role_recipients(role_names: Sequence[str]):
    members = select(WorkflowUserRole.user_id).join(WorkflowUserRole.role).where(WorkflowRole.name.in_(role_names))
    return select(WorkflowUser.id).where(WorkflowUser.id.in_(members), WorkflowUser.email != "")


def _admin_owner_recipients(db: Session, task: WorkflowInstanceTask, *, recipient: str | None = None) -> dict[str, str]:
    recipients = {email: settings.default_locale for email in settings.email_receivers_erroneous_tasks if email and (recipient is None or email == recipient)}
    owner = get_workflow_owner(task.workflow_instance.name)
    if owner:
        owners = _role_recipients([owner]).with_only_columns(WorkflowUser.email, WorkflowUser._locale)
        if recipient is not None:
            owners = owners.where(WorkflowUser.email == recipient)
        recipients.update({email: locale or settings.default_locale for email, locale in db.execute(owners)})
    return recipients


@events.transactional_event_handler(events.TaskReadyForRoleNotificationEvent)
def queue_role_mail(db: Session, event: events.TaskReadyForRoleNotificationEvent):
    task = db.get(WorkflowInstanceTask, event.task_id)
    if task is None or not task.state_ready or not workflow_providers.workflow_definition_available(task.workflow_instance.name):
        return
    # Read the roles just written by this store, including any changes to a previously loaded task.
    roles = db.scalars(select(WorkflowInstanceTaskRole.name).where(WorkflowInstanceTaskRole.workflow_instance_task_id == task.id)).all()
    lane = (task.workflow_instance.lane_mapping or {}).get(task.lane, {})
    cap = lane.get("notify_role_members_max") or DEFAULT_NOTIFY_ROLE_MEMBERS_MAX
    members = _role_recipients(roles)
    users = db.scalars(members.order_by(func.lower(WorkflowUser.email), WorkflowUser.id).limit(cap + 1)).all()
    for user_id in users[:cap]:
        _queue_notification(db, task.id, "task_ready_for_role_members", str(user_id))
    if len(users) > cap:
        total = db.scalar(select(func.count()).select_from(members.subquery()))
        log.warning("Capping role notification for task %s to %d of %d members", task.id, cap, total)
        for email in _admin_owner_recipients(db, task):
            _queue_notification(db, task.id, "role_notification_limit_exceeded", email, total_role_members=total, cap=cap)


@events.transactional_event_handler(events.TaskBecameErroneousEvent)
def queue_error_mail(db: Session, event: events.TaskBecameErroneousEvent):
    task = db.get(WorkflowInstanceTask, event.task_id)
    if task is not None and workflow_providers.workflow_definition_available(task.workflow_instance.name):
        for email in _admin_owner_recipients(db, task):
            _queue_notification(db, task.id, "task_became_erroneous", email)


@register_task(NOTIFICATION_TASK, retry_policy=NOTIFICATION_RETRY)
def send_notification_mail(db: Session, params: dict):
    """Deliver to one recipient, checking their current assignment or role again on retry."""
    task = db.get(WorkflowInstanceTask, uuid.UUID(params["task_id"]))
    if task is None or not workflow_providers.workflow_definition_available(task.workflow_instance.name):
        return
    template = params["template"]
    recipient = params["recipient"]
    roles = [role.name for role in task.lane_roles]
    context = {"task": task, "role_names": roles}
    if template in ("user_assigned_to_task", "task_ready_for_role_members"):
        user = db.get(WorkflowUser, uuid.UUID(recipient))
        if user is None or not user.email or not task.state_ready:
            return
        if template == "user_assigned_to_task" and user.id != task.assigned_user_id:
            return
        if template == "task_ready_for_role_members" and (
            task.assigned_user_id is not None or not any(link.role.name in roles for link in user.roles)
        ):
            return
        email, locale = user.email, user.locale
        context["user"] = user
    else:
        email = recipient
        locale = _admin_owner_recipients(db, task, recipient=email).get(email)
        if locale is None:
            return
        if template == "role_notification_limit_exceeded":
            context.update(cap=params["cap"], total_role_members=params["total_role_members"])

    _ = make_translator(locale)
    subjects = {
        "user_assigned_to_task": _('A task is assigned to you in "{workflow_title}"'),
        "task_ready_for_role_members": _('A task is waiting in your role for "{workflow_title}"'),
        "role_notification_limit_exceeded": _('Role notification limit exceeded for "{workflow_title}"'),
        "task_became_erroneous": _('A task became erroneous "{workflow_title}"'),
    }
    workflow_title = _translated_instance_title(task, locale)
    subject = subjects[template].format(workflow_title=workflow_title)
    body = compile_email_template(
        template=template + ".mako",
        params={**context, "workflow_title": workflow_title, "task_title": _translated_task_title(task, locale)},
        locale=locale,
    )
    sent = mail.send_mail(
        subject=subject,
        content=body,
        recipient_or_recipients_list=email,
        attachments={},
        classify_delivery_errors=True,
    )
    return {"sent": sent}


def send_erroneous_tasks_reminder_mail(db: Session) -> int:
    """Send the daily digest of erroneous tasks.

    wf-admin members and settings.email_receivers_erroneous_tasks get a global digest
    over all workflows; wf-owner role members get a digest limited to their own
    workflows (unless they already receive the global one). Tasks not yet included in
    any sent digest (error_reported_at is NULL) are marked as new.
    """
    tasks = [t for t in get_erroneous_tasks(db) if workflow_providers.workflow_definition_available(t.workflow_instance.name)]
    if not tasks:
        return 0

    # email -> locale
    admin_recipients: dict[str, str] = {}
    locale_by_email: dict[str, str] = {}
    for u in get_users_of_role(db=db, role_name="wf-admin"):
        if u.email:
            admin_recipients[u.email] = u.locale
            locale_by_email[u.email] = u.locale

    # email -> (locale, owned workflow names); admins are skipped (global digest wins)
    owner_recipients: dict[str, tuple[str, set[str]]] = {}
    for owner_role, wf_names in get_wf_owner_role_to_workflow_mapping().items():
        for u in get_users_of_role(db=db, role_name=owner_role):
            if not u.email or u.email in admin_recipients:
                continue
            locale_by_email[u.email] = u.locale
            _locale, owned = owner_recipients.setdefault(u.email, (u.locale, set()))
            owned.update(wf_names)

    role_emails = set(admin_recipients) | set(owner_recipients)
    if role_emails:
        opted_out = set(
            db.execute(
                select(WorkflowUser.email).where(
                    WorkflowUser.email.in_(role_emails),
                    WorkflowUser.receive_error_task_reminder == false(),
                ),
            ).scalars(),
        )
        for email in opted_out:
            admin_recipients.pop(email, None)
            owner_recipients.pop(email, None)

    # The statically configured receivers always get the global digest (no opt-out).
    for email in settings.email_receivers_erroneous_tasks:
        if email:
            admin_recipients.setdefault(email, locale_by_email.get(email, settings.default_locale))
            owner_recipients.pop(email, None)

    num_sent = 0
    reported_tasks: set[WorkflowInstanceTask] = set()

    def _send_digest(email: str, locale: str, recipient_tasks: list[WorkflowInstanceTask]):
        nonlocal num_sent
        _ = make_translator(locale)

        def _item(t: WorkflowInstanceTask) -> dict:
            workflow_title = _translated_instance_title(t, locale)
            if t.workflow_instance.subtitle:
                workflow_title += " / " + t.workflow_instance.subtitle
            title = f"{workflow_title} - {_translated_task_title(t, locale)}"
            if t.error_at:
                title += " (" + _("erroneous since {date}").format(date=_format_error_date(t.error_at, locale)) + ")"
            return {
                "title": title,
                "is_new": t.error_reported_at is None,
                "admin_url": _generate_workflow_instance_admin_url(t.workflow_instance.id),
            }

        items = [_item(t) for t in recipient_tasks]
        params = {
            "items": items,
            "n_total": len(items),
            "n_new": sum(1 for i in items if i["is_new"]),
        }

        text = compile_email_template(template="erroneous_tasks_reminder.mako", params=params, locale=locale)

        subject = _("Erroneous workflow tasks: {n_total} total, {n_new} new").format(
            n_total=params["n_total"],
            n_new=params["n_new"],
        )

        try:
            sent = mail.send_text_mail(
                subject=subject,
                content=text,
                recipient_or_recipients_list=email,
                attachments=dict(),
            )
        except Exception:
            log.exception(f"Failed to send erroneous_tasks_reminder to '{email}', continuing with remaining recipients")
            return

        if sent:
            reported_tasks.update(recipient_tasks)
            num_sent += 1

    for email, locale in admin_recipients.items():
        _send_digest(email, locale, tasks)

    for email, (locale, owned_wfs) in owner_recipients.items():
        recipient_tasks = [t for t in tasks if t.workflow_instance.name in owned_wfs]
        if recipient_tasks:
            _send_digest(email, locale, recipient_tasks)

    # Only tasks that were part of at least one sent mail count as reported.
    if reported_tasks:
        now = dt_now_naive()
        for t in reported_tasks:
            if t.error_reported_at is None:
                t.error_reported_at = now
        db.flush()

    log.info(f"Sent erroneous_tasks_reminder to {num_sent} recipients ({len(tasks)} erroneous tasks)")

    return num_sent
