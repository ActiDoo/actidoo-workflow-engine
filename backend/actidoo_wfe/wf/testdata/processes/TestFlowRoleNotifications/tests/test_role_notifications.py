# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from collections import Counter

from sqlalchemy import func, select, update

from actidoo_wfe.async_scheduling import TaskQueue, TaskResult
from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.helpers import mail
from actidoo_wfe.testing.utils import drain_task_queue
from actidoo_wfe.wf import service_user
from actidoo_wfe.wf.mail import NOTIFICATION_TASK
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

# Must match the "Process ID" in the bpmn file and the folder name in actidoo_wfe/wf/processes
WF_NAME = "TestFlowRoleNotifications"


def test_taskInRoleLane_sendsMailToAllRoleMembers_underCap(db_engine_ctx, mock_send_text_mail):
    """Lane with notify_role_members='true' broadcasts to all role members when count is at/below cap.

    BPMN sets notify_role_members_max='2'; we set up exactly 2 role members.
    """
    with db_engine_ctx():
        db_session = SessionLocal()

        workflow = WorkflowDummy(
            db_session=db_session,
            users_with_roles={
                "initiator": ["wf-user"],
                "member1@example.com": ["wf-user", "wf-test-role"],
                "member2@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        # Initiator advances past the init-lane task; the role-lane task then becomes ready.
        workflow.user("initiator").submit({}, workflow.workflow_instance_id)

        # Two role members, each gets a personalised mail.
        drain_task_queue()

        assert len(mock_send_text_mail) == 2
        for email in mock_send_text_mail:
            assert "A task is waiting in your role" in email["subject"]
        recipients = {e["recipients"] for e in mock_send_text_mail}
        assert recipients == {"member1@example.com", "member2@example.com"}


def test_taskInRoleLane_capsRecipientsToFirstN_whenRoleExceedsCap(db_engine_ctx, mock_send_text_mail):
    """When role members exceed cap, send to the first N (deterministically sorted by email)."""
    with db_engine_ctx():
        db_session = SessionLocal()

        workflow = WorkflowDummy(
            db_session=db_session,
            users_with_roles={
                "initiator": ["wf-user"],
                # 3 members exceeds the lane's cap of 2 -> broadcast capped to first 2 by email.
                "member1@example.com": ["wf-user", "wf-test-role"],
                "member2@example.com": ["wf-user", "wf-test-role"],
                "member3@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        workflow.user("initiator").submit({}, workflow.workflow_instance_id)

        # Two task-ready mails (cap=2). No admin/owner configured -> no limit-warning mail.
        drain_task_queue()

        task_mails = [e for e in mock_send_text_mail if "A task is waiting in your role" in e["subject"]]
        assert len(task_mails) == 2
        recipients = {e["recipients"] for e in task_mails}
        assert recipients == {"member1@example.com", "member2@example.com"}

        limit_mails = [e for e in mock_send_text_mail if "Role notification limit exceeded" in e["subject"]]
        assert len(limit_mails) == 0


def test_taskInRoleLane_sendsLimitWarningMail_whenRoleExceedsCap(db_engine_ctx, mock_send_text_mail, monkeypatch):
    """When the cap is exceeded, an additional warning mail is sent to configured admins."""
    from actidoo_wfe.settings import settings

    monkeypatch.setattr(settings, "email_receivers_erroneous_tasks", ["admin@example.com"])

    with db_engine_ctx():
        db_session = SessionLocal()

        workflow = WorkflowDummy(
            db_session=db_session,
            users_with_roles={
                "initiator": ["wf-user"],
                "member1@example.com": ["wf-user", "wf-test-role"],
                "member2@example.com": ["wf-user", "wf-test-role"],
                "member3@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        workflow.user("initiator").submit({}, workflow.workflow_instance_id)

        # 2 capped task mails + 1 admin warning mail
        drain_task_queue()

        limit_mails = [e for e in mock_send_text_mail if "Role notification limit exceeded" in e["subject"]]
        assert len(limit_mails) == 1
        # New per-recipient loop: each admin/owner gets their own mail (string recipient).
        assert limit_mails[0]["recipients"] == "admin@example.com"
        assert "3 members" in limit_mails[0]["content"]
        assert "cap of 2" in limit_mails[0]["content"]


def test_taskInRoleLane_rendersMailInRecipientLocale(db_engine_ctx, mock_send_text_mail):
    """Each recipient receives the task-ready mail in their own user.locale."""
    with db_engine_ctx():
        db_session = SessionLocal()

        workflow = WorkflowDummy(
            db_session=db_session,
            users_with_roles={
                "initiator": ["wf-user"],
                "de-user@example.com": ["wf-user", "wf-test-role"],
                "en-user@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )

        workflow.user("de-user@example.com").user.locale = "de-DE"
        workflow.user("en-user@example.com").user.locale = "en-US"
        db_session.commit()

        workflow.user("initiator").submit({}, workflow.workflow_instance_id)

        drain_task_queue()
        assert len(mock_send_text_mail) == 2

        by_recipient = {e["recipients"]: e for e in mock_send_text_mail}

        de_mail = by_recipient["de-user@example.com"]
        assert "wartet eine Aufgabe für" in de_mail["subject"], f"Got subject: {de_mail['subject']}"
        assert "Hallo " in de_mail["content"]
        assert "Aufgabe:" in de_mail["content"]
        # Sie-form check
        assert "Ihrer Rolle" in de_mail["content"] or "Ihren Rollen" in de_mail["content"]

        en_mail = by_recipient["en-user@example.com"]
        assert "A task is waiting in your role" in en_mail["subject"]
        assert "Hello " in en_mail["content"]
        assert "Task:" in en_mail["content"]


def test_retry_only_the_temporarily_refused_recipient_once(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "initiator": ["wf-user"],
                "accepted@example.com": ["wf-user", "wf-test-role"],
                "busy@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        attempts = Counter()

        def send(*, recipient_or_recipients_list, **kwargs):
            attempts[recipient_or_recipients_list] += 1
            if recipient_or_recipients_list == "busy@example.com":
                raise mail.TemporaryMailFailure("server busy")
            return True

        monkeypatch.setattr(mail, "send_mail", send)
        workflow.user("initiator").submit({}, workflow.workflow_instance_id)
        drain_task_queue()
        assert attempts == {"accepted@example.com": 1, "busy@example.com": 1}
        with SessionMaker.begin() as observer:
            pending = observer.scalars(select(TaskQueue)).one()
            failure = observer.scalars(select(TaskResult).where(TaskResult.name == NOTIFICATION_TASK, TaskResult.is_error)).one()
            assert pending.params["recipient"] == failure.params["recipient"] == str(workflow.user("busy@example.com").user.id)
            assert pending.key_concurrent == failure.key_concurrent
            assert 590 <= (pending.execute_after - failure.executed_at).total_seconds() <= 620
            observer.execute(update(TaskQueue).values(execute_after=func.current_timestamp()))
        drain_task_queue()
        assert attempts == {"accepted@example.com": 1, "busy@example.com": 2}
        with SessionMaker() as observer:
            assert observer.scalars(select(TaskQueue)).all() == []
            assert len(observer.scalars(select(TaskResult).where(TaskResult.is_error)).all()) == 2


def test_queued_role_mail_skips_a_recipient_who_lost_the_role(db_engine_ctx, mock_send_text_mail):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "initiator": ["wf-user"],
                "member@example.com": ["wf-user", "wf-test-role"],
            },
            workflow_name=WF_NAME,
            start_user="initiator",
        )
        workflow.user("initiator").submit({}, workflow.workflow_instance_id)
        with SessionMaker() as observer:
            assert observer.scalar(select(TaskQueue.id).where(TaskQueue.name == NOTIFICATION_TASK)) is not None

        service_user.assign_roles(db, workflow.user("member@example.com").user.id, ["wf-user"])
        db.commit()
        drain_task_queue()

        assert mock_send_text_mail == []
        with SessionMaker() as observer:
            result = observer.scalars(select(TaskResult).where(TaskResult.name == NOTIFICATION_TASK)).one()
            assert not result.is_error
