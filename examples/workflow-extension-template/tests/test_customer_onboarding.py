# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""A workflow is tested like its users drive it: start it, submit its forms, look at what it stored."""

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.read_views import workflow_view_instances
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from sqlalchemy import select

CUSTOMER = {"company": "Acme Ltd", "segment": "mid", "contact_email": "office@acme.example", "notes": "Met at the fair"}


def test_an_onboarding_goes_from_sales_to_the_back_office(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = WorkflowDummy(
            db_session=db,
            users_with_roles={"sam": ["wf-user"], "olga": ["wf-user", "wf-owner"]},
            workflow_name="CustomerOnboarding",
            start_user="sam",
        )

        # The first task belongs to who started the onboarding.
        wf.user("sam").submit(CUSTOMER, wf.workflow_instance_id)
        instances = workflow_view_instances
        assert db.execute(select(instances.c.subtitle, instances.c.status).where(instances.c.id == wf.workflow_instance_id)).one() == ("Acme Ltd", "running")

        # The second one waits for a member of the back office, who sees what sales entered.
        (check,) = wf.user("olga").get_usertasks(wf.workflow_instance_id, 1)
        assert check.data["company"] == "Acme Ltd"
        wf.user("sam").get_usertasks(wf.workflow_instance_id, 0)
        wf.user("olga").assign_submit(wf.workflow_instance_id, {"decision": "approve"})
        wf.assert_completed()
