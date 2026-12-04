# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import datetime
from zoneinfo import ZoneInfo

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.models import WorkflowInstanceTask
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

WF_NAME = "TestFlow_TaskCompletion"
FIRST_RUN_COMPLETED_AT = datetime.datetime(2026, 1, 15, 10, 0, 0)


def _run(runs: int):
    dummy = WorkflowDummy(
        db_session=SessionLocal(),
        users_with_roles={"initiator": ["wf-user"]},
        workflow_name=WF_NAME,
        start_user="initiator",
    )
    user = dummy.user("initiator")
    instance_id = dummy.workflow_instance_id
    for run in range(1, runs + 1):
        (request,) = user.get_usertasks(instance_id, 1)
        user.submit({}, instance_id)
        if run == 1:
            dummy.db.get(WorkflowInstanceTask, request.id).completed_at = FIRST_RUN_COMPLETED_AT
            dummy.db.commit()
        user.submit({"rework": run < runs}, instance_id)
    (dates,) = user.get_usertasks(instance_id, 1)
    return dates.data


def test_first_is_the_default_and_last_takes_the_latest_completed_run(db_engine_ctx):
    with db_engine_ctx():
        data = _run(runs=2)

    assert data["first_day"] == "15.01.2026"
    assert data["first_datetime"] == "15.01.2026 11:00:00"
    assert data["last_day"] == datetime.datetime.now(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y")
    assert data["last_datetime"] != "??:??"


def test_last_with_a_single_run_is_that_run(db_engine_ctx):
    with db_engine_ctx():
        data = _run(runs=1)

    assert data["first_datetime"] == data["last_datetime"] == "15.01.2026 11:00:00"
