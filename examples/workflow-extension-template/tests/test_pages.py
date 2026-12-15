# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""A page is tested like a request for it: render it for a user and look at what it shows."""

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def _onboarding(db) -> WorkflowDummy:
    """An onboarding that Sam started and entered the customer for. It waits for the back office."""
    wf = WorkflowDummy(
        db_session=db,
        users_with_roles={"sam": ["wf-user"], "ben": ["wf-user"], "olga": ["wf-user", "wf-owner"]},
        workflow_name="CustomerOnboarding",
        start_user="sam",
    )
    wf.user("sam").submit({"company": "Acme Ltd", "segment": "mid"}, wf.workflow_instance_id)
    return wf


def _records(db, wf: WorkflowDummy, user: str) -> list:
    return render_page(db, "onboardings", wf.user(user).user.id).records("onboardings").ITEMS


def test_a_user_gets_their_own_onboardings_and_an_owner_gets_all(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _onboarding(db)

        assert [record.key for record in _records(db, wf, "sam")] == [str(wf.workflow_instance_id)]
        assert [record.key for record in _records(db, wf, "olga")] == [str(wf.workflow_instance_id)]
        assert _records(db, wf, "ben") == []


def test_a_record_tells_where_its_onboarding_waits(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _onboarding(db)

        (record,) = _records(db, wf, "sam")
        assert (record.data["customer"], record.data["waits_for"], record.data["waits_with"]) == ("Acme Ltd", "Check customer", "Back office")

        wf.user("olga").assign_submit(wf.workflow_instance_id, {"decision": "approve"})
        (record,) = _records(db, wf, "sam")
        assert (record.data["status"], record.data["waits_for"], record.data["duration_days"]) == ("completed", None, 0)


def test_only_a_completed_onboarding_offers_to_onboard_the_customer_again(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _onboarding(db)
        assert _records(db, wf, "sam")[0].actions == []

        wf.user("olga").assign_submit(wf.workflow_instance_id, {"decision": "approve"})
        assert [action.key for action in _records(db, wf, "sam")[0].actions] == ["again"]


def test_the_figures_cover_what_the_user_gets(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _onboarding(db)

        page = render_page(db, "onboardings", wf.user("olga").user.id, view="figures")
        total, running, duration = page.of_type("key_figure")
        assert [page.aggregate(figure).groups[0].value for figure in (total, running, duration)] == [1, 1, None]
        _, by_status = page.of_type("chart")
        assert [(group.group, group.value) for group in page.aggregate(by_status).groups] == [("running", 1)]

        # Ben started none, so his figures count none.
        nothing = render_page(db, "onboardings", wf.user("ben").user.id, view="figures")
        assert nothing.aggregate(nothing.of_type("key_figure")[0]).groups[0].value == 0

        # A completed onboarding has a duration to average: this one ended on the day it started.
        wf.user("olga").assign_submit(wf.workflow_instance_id, {"decision": "approve"})
        assert page.aggregate(duration).groups[0].value == 0


def test_a_german_user_reads_the_labels_in_german(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _onboarding(db)
        db.get(WorkflowUser, wf.user("sam").user.id).locale = "de-DE"
        db.commit()

        page = render_page(db, "onboardings", wf.user("sam").user.id)
        assert page.block("since").label == "Gestartet seit"
        fields = {field.name: field for field in page.records("onboardings").model.fields}
        assert (fields["customer"].label, fields["waits_for"].label) == ("Kunde", "Wartet auf")
        # The status stays a code in the record; the field says what to show for it.
        assert fields["status"].values["running"] == "Laufend"
