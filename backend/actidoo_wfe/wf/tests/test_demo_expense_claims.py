# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The demo page end to end: who sees which claims, the course of a claim, the figures and the demo projection."""

import datetime
import uuid

import pytest

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.exceptions import PageNotFoundError, ValidationResultContainsErrors
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.testdata.datamodels.demo_expense_model import DemoExpense, register_demo_expense
from actidoo_wfe.wf.testdata.demo_expenses import FAILING_TITLE, DemoExpenseFact, register_demo_claims_source, register_demo_expense_facts, register_demo_expenses, register_demo_pages
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.fixture(autouse=True)
def _registered(isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs):
    register_demo_expense()
    register_demo_expense_facts()
    register_demo_claims_source()
    register_demo_expenses()
    register_demo_pages()


def _claims(db) -> WorkflowDummy:
    """Two claims of the editor: lunch is recorded, the taxi is still to be entered."""
    for model in (DemoExpense, DemoExpenseFact):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    claims = WorkflowDummy(
        db_session=db,
        users_with_roles={"editor": ["wf-user", "demo-editor"], "viewer": ["wf-user", "demo-viewer"], "outsider": ["wf-user"]},
        workflow_name="TestFlowDemoExpenseCreate",
        start_user="editor",
    )
    claims.lunch = claims.workflow_instance_id
    claims.user("editor").submit(task_data={"title": "Lunch", "amount": 42.5, "category": "Food"}, workflow_instance_id=claims.lunch)
    claims.taxi = service_application.start_workflow(db=db, name="TestFlowDemoExpenseCreate", user_id=claims.user("editor").user.id)
    db.commit()
    return claims


def _page(db, claims: WorkflowDummy, user: str, /, **values):
    return render_page(db, "demo_expense_claims", claims.user(user).user.id, **values)


def _timeline(page):
    return next(block for block in page.blocks if block.type == "timeline")


def test_a_claim_appears_when_the_editor_submits_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        records = {record.key: record.data for record in _page(db, claims, "editor").records("claims").ITEMS}

        assert set(records) == {str(claims.lunch)}
        lunch = records[str(claims.lunch)]
        assert (lunch["title"], lunch["amount"], lunch["category"], lunch["status"]) == ("Lunch", 42.5, "Food", "completed")
        assert _page(db, claims, "editor", claims=str(claims.taxi)).block("claims").selected is None
        with pytest.raises(ValidationResultContainsErrors):
            claims.user("editor").submit(task_data={"title": "Taxi", "category": "Travel"}, workflow_instance_id=claims.taxi)
        claims.user("editor").submit(task_data={"title": "Taxi", "amount": 12, "category": "Travel"}, workflow_instance_id=claims.taxi)
        assert _page(db, claims, "editor", claims=str(claims.taxi)).block("claims").selected == str(claims.taxi)


def test_a_viewer_sees_what_has_been_recorded(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        assert [record.key for record in _page(db, claims, "viewer").records("claims").ITEMS] == [str(claims.lunch)]
        # Asking for the running claims does not widen what a viewer gets.
        assert _page(db, claims, "viewer", status="running").records("claims").COUNT == 0
        assert _page(db, claims, "viewer", claims=str(claims.taxi)).block("claims").selected is None


def test_the_status_and_the_start_narrow_the_claims(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        running = _page(db, claims, "editor", status="running")

        assert running.block("claims").params == {"status": "running", "since": None}
        assert running.records("claims").COUNT == 0

        today = datetime.datetime.now(datetime.timezone.utc).date()
        assert _page(db, claims, "editor", since=(today - datetime.timedelta(days=1)).isoformat()).records("claims").COUNT == 1
        assert _page(db, claims, "editor", since=(today + datetime.timedelta(days=2)).isoformat()).records("claims").COUNT == 0


def test_the_figures_cover_the_claims_the_user_sees(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def figures(user, **values):
            page = _page(db, claims, user, view="figures", **values)
            return {block.label: page.aggregate(block).groups[0].value for block in page.of_type("key_figure")}

        update_projections(db)
        assert figures("editor") == {"Original claims": 1, "Change requests": 0, "Current total amount": 42.5, "Average current expense": 42.5, "Average original claim duration (hours)": 0}
        # A viewer sees what has been recorded, and the figures count no more than that.
        assert figures("viewer") == {"Original claims": 1, "Change requests": 0, "Current total amount": 42.5, "Average current expense": 42.5, "Average original claim duration (hours)": 0}
        # The inputs narrow the figures as they narrow the table.
        assert figures("editor", status="running") == {"Original claims": 0, "Change requests": 0, "Current total amount": 0, "Average current expense": None, "Average original claim duration (hours)": None}

        page = _page(db, claims, "editor", view="figures")
        by_category, per_month = page.of_type("chart")
        assert [(group.group, group.value) for group in page.aggregate(by_category).groups] == [("Food", 42.5)]
        assert [group.value for group in page.aggregate(per_month).groups] == [1]


def test_a_changed_expense_counts_once_in_the_amounts(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor").user.id
        change = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_claims", source_name="demo_expense_claims", params={}, key=str(claims.lunch), action="change")
        db.commit()
        with pytest.raises(ValidationResultContainsErrors):
            claims.user("editor").submit(task_data={"title": "Team lunch", "amount": -1, "category": "Food"}, workflow_instance_id=change)
        claims.user("editor").submit(task_data={"title": "Team lunch", "amount": 50, "category": "Food", "change_reason": "Tip on the receipt"}, workflow_instance_id=change)

        rows = {row.key: row for row in _page(db, claims, "editor").records("claims").ITEMS}
        original, correction = rows[str(claims.lunch)], rows[str(change)]
        assert (original.data["kind"], original.data["version"], original.data["amount"], original.actions) == ("CREATE", 1, 42.5, [])
        assert (correction.data["kind"], correction.data["version"], correction.data["amount"]) == ("UPDATE", 2, 50)
        assert [action.key for action in correction.actions] == ["change"]
        for submission in (original, correction):
            detail = _page(db, claims, "viewer", claims=submission.key)
            history = detail.records("history").ITEMS
            assert [(row.data["title"], row.data["version"], row.data["amount"]) for row in history] == [("Team lunch", 2, 50), ("Lunch", 1, 42.5)]
        form = _timeline(_page(db, claims, "viewer", claims=correction.key)).items[0].form
        response = service_application.get_page_task_form(
            db=db, user_id=claims.user("viewer").user.id, page_name="demo_expense_claims", source_name=form.source,
            params=form.params, instance_id=change, task_id=uuid.UUID(form.task),
        )
        assert response.data["change_reason"] == "Tip on the receipt"

        page = _page(db, claims, "editor", view="figures")
        figures = {block.label: page.aggregate(block).groups[0].value for block in page.of_type("key_figure")}

        # The change is a claim of its own, but the expense amounts to what it is now.
        assert (figures["Original claims"], figures["Change requests"], figures["Current total amount"], figures["Average current expense"]) == (1, 1, 50, 50)
        claims.user("editor").submit(task_data={"title": "Taxi", "amount": 12, "category": "Travel"}, workflow_instance_id=claims.taxi)
        assert _page(db, claims, "viewer", claims=str(change)).records("history").COUNT == 2
        assert [row.key for row in _page(db, claims, "viewer").records("claims", f_kind="UPDATE").ITEMS] == [str(change)]


def test_how_long_a_claim_took_follows_in_the_background(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def runtimes():
            records = _page(db, claims, "editor").records("claims")
            return {record.key: record.data["runtime_hours"] for record in records.ITEMS}, [(projection.name, projection.status) for projection in records.projections]

        # The claims are there at once; what the projection derives is not yet.
        assert runtimes() == ({str(claims.lunch): None}, [("demo_expense_facts", "rebuilding")])

        assert update_projections(db) == {"published": 2}

        assert runtimes() == ({str(claims.lunch): 0}, [("demo_expense_facts", "up_to_date")])


def test_the_demo_projection_fails_for_a_claim_with_the_title_that_asks_for_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        claims.user("editor").submit(task_data={"title": FAILING_TITLE, "amount": 1, "category": "Food"}, workflow_instance_id=claims.taxi)

        assert update_projections(db) == {"published": 1, "failed": 1}

        records = _page(db, claims, "editor").records("claims")
        assert [(projection.name, projection.status) for projection in records.projections] == [("demo_expense_facts", "updating")]


def test_the_selected_claim_shows_its_course(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        page = _page(db, claims, "editor", claims=str(claims.lunch))

        assert (page.block("claims").selectable, page.block("claims").selected) == ("detail", str(claims.lunch))
        (entered,) = _timeline(page).items
        assert (entered.title, entered.subtitle, entered.state) == ("Enter Expense", "Editor", "completed")
        # The source grants task data, so the form the claim was entered with can be opened.
        assert (entered.form.source, entered.form.instance) == ("demo_expense_claims", str(claims.lunch))


def test_the_page_is_translated_and_closed_to_other_roles(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        db.get(WorkflowUser, claims.user("editor").user.id).locale = "de-DE"
        db.commit()

        page = _page(db, claims, "editor", claims=str(claims.lunch))

        assert page.response.title == "Spesenanträge"
        assert [option.label for option in page.block("status").options] == ["Alle", "Laufend", "Abgeschlossen", "Abgebrochen"]
        assert _timeline(page).title == "Verlauf"
        described = page.records("claims").model
        assert described.label == "Spesenanträge"
        assert next(field.values for field in described.fields if field.name == "kind") == {"CREATE": "Erstantrag", "UPDATE": "Änderungsantrag"}
        assert [field.label for field in described.fields] == ["Titel", "Betrag", "Kategorie", "Antragsart", "Version", "Vorgang", "Status", "Gestartet", "Eingereicht am", "Gestartet von", "Laufzeit (Stunden)"]

        with pytest.raises(PageNotFoundError):
            _page(db, claims, "outsider")


def test_an_editor_can_change_a_recorded_expense_from_its_claim(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor").user.id

        offered = {record.key: [action.key for action in record.actions] for record in _page(db, claims, "editor").records("claims").ITEMS}
        assert offered == {str(claims.lunch): ["change"]}
        assert [record.actions for record in _page(db, claims, "viewer").records("claims").ITEMS] == [[]]

        started = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_claims", source_name="demo_expense_claims", params={}, key=str(claims.lunch), action="change")
        db.commit()

        change = claims.user("editor").get_usertasks(started, 1)[0]
        assert (change.data["title"], change.data["amount"]) == ("Lunch", 42.5)
        # The button of the page is there for who may enter an expense.
        assert [block.label for block in _page(db, claims, "editor").blocks if block.type == "start_workflow"] == ["Enter an expense"]
        assert [block for block in _page(db, claims, "viewer").blocks if block.type == "start_workflow"] == []


def test_the_expenses_are_records_that_open_with_their_versions(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor, viewer = claims.user("editor").user.id, claims.user("viewer").user.id

        page = render_page(db, "demo_expense_records", editor)
        table = page.block("records")
        # The table offers the export and leaves the long description to the opened expense.
        assert (table.export, "description" in table.columns) == (True, False)
        records = page.records("records")
        assert records.data_model == "DemoExpense"
        (lunch,) = records.ITEMS
        assert (lunch.data["title"], lunch.data["version"], [action.key for action in lunch.actions]) == ("Lunch", 1, ["edit"])
        # A viewer reads the expenses but cannot change them.
        assert [record.actions for record in render_page(db, "demo_expense_records", viewer).records("records").ITEMS] == [[]]

        started = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=lunch.key, action="edit")
        db.commit()
        claims.user("editor").submit(task_data={"title": "Lunch for two", "amount": 80, "category": "Food", "description": ""}, workflow_instance_id=started)

        versions = service_application.get_page_record_versions(db=db, user_id=viewer, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=lunch.key).versions
        assert [(version.data["version"], version.data["title"]) for version in versions] == [(1, "Lunch"), (2, "Lunch for two")]


def test_the_demo_area_holds_what_each_user_may_use(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def menu(user):
            return [(area.id, area.label, [(entry.kind, entry.label) for entry in area.entries]) for area in service_application.list_areas(db=db, user_id=claims.user(user).user.id)]

        reports = ("demo_reports", "Reports", [("page", "Expense summary")])
        assert menu("editor") == [
            ("demo_expenses", "Expenses", [("page", "Expense claims"), ("page", "Expense register"), ("workflow_start", "Enter an expense")]),
            reports,
        ]
        # A viewer reads the page and the records, but may not enter an expense.
        assert menu("viewer") == [("demo_expenses", "Expenses", [("page", "Expense claims"), ("page", "Expense register")]), reports]
        assert menu("outsider") == []
