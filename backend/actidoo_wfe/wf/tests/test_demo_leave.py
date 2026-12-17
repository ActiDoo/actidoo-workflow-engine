# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from datetime import date
from types import SimpleNamespace

import pytest

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.settings import settings
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.venusian_scan import scan_modules
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.exceptions import ValidationResultContainsErrors
from actidoo_wfe.wf.testdata import demo_leave
from actidoo_wfe.wf.testdata.datamodels import demo_leave_model
from actidoo_wfe.wf.testdata.datamodels.demo_leave_model import LeaveRequest
from actidoo_wfe.wf.testdata.demo_leave import WORKFLOW, LeaveMonth, _leave_facts, _notice_band
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.mark.parametrize(("days", "band"), [(-1, "late"), (0, "week"), (6, "week"), (7, "month"), (29, "month"), (30, "early")])
def test_notice_band(days, band):
    assert _notice_band(days) == band


def test_rebuild_keeps_the_day_of_submission_even_if_the_time_zone_changes(monkeypatch):
    sent = SimpleNamespace(task_name="RequestLeave", status="completed", data={"leave_start": "2030-02-06", "leave_end": "2030-02-06"})
    stored = SimpleNamespace(task_name="RecordLeave", status="completed", data={"submitted_on": "2030-01-31"})
    for zone in ("Europe/Berlin", "UTC"):
        monkeypatch.setattr(settings, "time_zone", zone)
        notice, _ = _leave_facts(SimpleNamespace(tasks=(sent, stored)))
        assert notice.notice_band == "week"
    unknown, _ = _leave_facts(SimpleNamespace(tasks=(sent,)))
    assert unknown.notice_band is None
    sent.data = {}
    (missing,) = _leave_facts(SimpleNamespace(tasks=(sent,)))
    assert missing.notice_band is None


@pytest.mark.parametrize("decision", ["approved", "declined"])
def test_leave_request_and_reports(
    db_engine_ctx,
    isolated_data_model_registry,
    isolated_data_source_registry,
    isolated_projection_registry,
    isolated_page_registry,
    isolated_area_registry,
    isolated_catalogs,
    decision,
):
    scan_modules(demo_leave_model, demo_leave)
    with db_engine_ctx():
        db = SessionLocal()
        wf = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "employee": ["wf-user", "demo-editor"],
                "reviewer": ["wf-user", "wf-admin"],
                "other": ["wf-user", "demo-viewer"],
            },
            workflow_name=WORKFLOW,
            start_user="employee",
        )
        employee, reviewer, other = (wf.user(key) for key in ("employee", "reviewer", "other"))
        instance = wf.workflow_instance_id

        def requests(user):
            return render_page(db, "demo_leave_requests", user.user.id).records("requests")

        def report():
            return render_page(db, "demo_leave_report", other.user.id)

        update_projections(db)
        assert requests(employee).COUNT == 0
        with pytest.raises(ValidationResultContainsErrors):
            employee.submit({"leave_start": "2030-01-31", "leave_end": "2030-01-30"}, instance)
        employee.submit({"leave_start": "2030-01-31", "leave_end": "2030-02-02"}, instance)
        (row,) = requests(employee).ITEMS
        assert row.data["version"] == 1
        assert row.data["status"] == "pending" and row.data["days"] == 3
        assert row.data["notice_days"] == (date(2030, 1, 31) - date.fromisoformat(row.data["submitted_on"])).days
        assert requests(other).COUNT == 0
        assert reviewer.get_usertasks(instance, 1)[0].data["leave_start"] == "2030-01-31"
        reviewer.assign_submit(instance, {"decision": decision})
        assert requests(employee).ITEMS[0].data["status"] == decision
        assert [(r.version, r.status, r.is_current) for r in db.query(LeaveRequest).order_by(LeaveRequest.version)] == [
            (1, "pending", False), (2, decision, True),
        ]
        assert len(render_page(db, "demo_leave_requests", employee.user.id, requests=row.key).of_type("task_form")) == 2
        update_projections(db)
        totals = report()
        assert [totals.aggregate(block).groups[0].value for block in totals.of_type("key_figure")] == [1, 3]
        notice, months = totals.of_type("chart")
        assert sum(g.value for g in totals.aggregate(notice).groups) == 1
        assert [(g.group, g.value) for g in totals.aggregate(months).groups] == [("2030-01", 1), ("2030-02", 2)]

        service_application.admin_delete_workflow(db, reviewer.user.id, instance)
        db.commit()
        assert requests(employee).ITEMS[0].data["status"] == decision
        assert not render_page(db, "demo_leave_requests", employee.user.id, requests=row.key).of_type("task_form")
        assert db.query(LeaveMonth).count() == 0


def test_cancellation_keeps_the_submitted_leave_and_records_the_outcome(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = WorkflowDummy(db_session=db, users_with_roles={"employee": ["wf-user", "demo-editor"], "admin": ["wf-user", "wf-admin"]},
                           workflow_name=WORKFLOW, start_user="employee")
        wf.user("employee").submit({"leave_start": "2030-02-01", "leave_end": "2030-02-02"}, wf.workflow_instance_id)
        service_application.admin_cancel_workflow(db, wf.user("admin").user.id, wf.workflow_instance_id, "Cancelled")
        db.commit()
        assert [r.status for r in db.query(LeaveRequest).order_by(LeaveRequest.version)] == ["pending", "cancelled"]
