# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.settings import settings
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.wf.exceptions import ValidationResultContainsErrors
from actidoo_wfe.wf.testdata.demo_leave import WORKFLOW, LeaveMonth, LeaveRequest, _leave_facts, _notice_band, register_demo_leave
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.mark.parametrize(("days", "band"), [(-1, "late"), (0, "week"), (6, "week"), (7, "month"), (29, "month"), (30, "early")])
def test_notice_band(days, band):
    assert _notice_band(days) == band


def test_a_request_is_submitted_on_the_day_of_the_deployment(monkeypatch):
    monkeypatch.setattr(settings, "time_zone", "Europe/Berlin")
    late = datetime(2030, 1, 30, 23, 30, tzinfo=timezone.utc)
    sent = SimpleNamespace(task_name="RequestLeave", status="completed", completed_at=late, data={"leave_start": "2030-01-31", "leave_end": "2030-01-31"})

    request, _ = _leave_facts(SimpleNamespace(status="running", tasks=(sent,)))

    # Half past eleven at night in UTC is the next day in Berlin, the day the leave starts.
    assert (request.submitted_on, request.notice_days) == (date(2030, 1, 31), 0)


@pytest.mark.parametrize("decision", ["approved", "declined"])
def test_leave_request_and_reports(
    db_engine_ctx,
    isolated_data_source_registry,
    isolated_projection_registry,
    isolated_page_registry,
    isolated_area_registry,
    isolated_catalogs,
    decision,
):
    register_demo_leave()
    with db_engine_ctx():
        for model in (LeaveRequest, LeaveMonth):
            model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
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
        update_projections(db)
        (row,) = requests(employee).ITEMS
        assert row.data["status"] == "pending" and row.data["days"] == 3
        assert row.data["notice_days"] == (date(2030, 1, 31) - date.fromisoformat(row.data["submitted_on"])).days
        assert requests(other).COUNT == 0
        assert reviewer.get_usertasks(instance, 1)[0].data["leave_start"] == "2030-01-31"
        reviewer.assign_submit(instance, {"decision": decision})
        update_projections(db)
        assert requests(employee).ITEMS[0].data["status"] == decision
        totals = report()
        assert [totals.aggregate(block).groups[0].value for block in totals.of_type("key_figure")] == [1, 3]
        notice, months = totals.of_type("chart")
        assert sum(g.value for g in totals.aggregate(notice).groups) == 1
        assert [(g.group, g.value) for g in totals.aggregate(months).groups] == [("2030-01", 1), ("2030-02", 2)]
