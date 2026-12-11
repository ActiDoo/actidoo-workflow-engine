# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The demo page end to end: who sees which claims, the course of a claim, the figures and the demo projection."""

import datetime
import uuid
from decimal import Decimal

import pytest

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.exceptions import PageNotFoundError, ValidationResultContainsErrors
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.testdata.datamodels.demo_expense_model import DemoExpense, register_demo_expense
from actidoo_wfe.wf.testdata.demo_expenses import FAILING_TITLE, DemoExpenseCorrection, DemoExpenseFact, register_demo_claims_source, register_demo_expense_facts, register_demo_expenses, register_demo_pages
from actidoo_wfe.wf.testdata.demo_leave import register_demo_leave
from actidoo_wfe.wf.tests.helpers.demo_trip import create_demo_tables, trip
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
    create_demo_tables()
    for model in (DemoExpenseFact, DemoExpenseCorrection):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    claims = WorkflowDummy(
        db_session=db,
        users_with_roles={"editor": ["wf-user", "demo-editor"], "viewer": ["wf-user", "demo-viewer"], "outsider": ["wf-user"]},
        workflow_name="TestFlowDemoExpenseCreate",
        start_user="editor",
    )
    claims.lunch = claims.workflow_instance_id
    claims.user("editor").submit(task_data=trip("Lunch", 42.5, "Food"), workflow_instance_id=claims.lunch)
    claims.taxi = service_application.start_workflow(db=db, name="TestFlowDemoExpenseCreate", user_id=claims.user("editor").user.id)
    db.commit()
    return claims


def _page(db, claims: WorkflowDummy, user: str, /, **values):
    return render_page(db, "demo_expense_records", claims.user(user).user.id, **values)


def _expense_id(db, instance):
    return str(db.query(DemoExpense.id).filter_by(workflow_instance_id=instance).scalar())


def _report(db, claims, user, **values):
    return render_page(db, "demo_expense_figures", claims.user(user).user.id, **values)


def test_a_claim_appears_when_the_editor_submits_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        records = {record.key: record.data for record in _page(db, claims, "editor").records("records").ITEMS}

        assert set(records) == {_expense_id(db, claims.lunch)}
        lunch = records[_expense_id(db, claims.lunch)]
        assert (lunch["title"], lunch["amount"], lunch["trip_start"], lunch["status"]) == ("Lunch", 42.5, "2026-05-12", "submitted")
        assert _page(db, claims, "editor", records=_expense_id(db, claims.taxi)).block("records").selected is None
        with pytest.raises(ValidationResultContainsErrors):
            claims.user("editor").submit(task_data={"title": "Taxi", "category": "Travel"}, workflow_instance_id=claims.taxi)
        claims.user("editor").submit(task_data=trip("Taxi", 12, "Travel"), workflow_instance_id=claims.taxi)
        assert _page(db, claims, "editor", records=_expense_id(db, claims.taxi)).block("records").selected == _expense_id(db, claims.taxi)


def test_a_viewer_sees_what_has_been_recorded(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        assert [record.key for record in _page(db, claims, "viewer").records("records").ITEMS] == [_expense_id(db, claims.lunch)]
        assert _page(db, claims, "viewer", records=_expense_id(db, claims.taxi)).block("records").selected is None


def test_itemized_receipt_is_checked_and_carried_into_corrections(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor")
        db.get(WorkflowUser, editor.user.id).locale = "de-DE"
        db.commit()
        data = trip("Ride", 10.10, "Travel")
        lines = data["line_items"]
        lines.append({**lines[0], "category": "Food", "item_description": "Lunch", "line_amount": 2.20})
        for invalid in ({"trip_end": "2026-05-01"}, {"line_items": []}, {"line_items": [{**lines[0], "line_amount": 1.234}]}):
            with pytest.raises(ValidationResultContainsErrors):
                editor.submit(task_data={**data, **invalid}, workflow_instance_id=claims.taxi)
        editor.submit(task_data={**data, "amount": 999}, workflow_instance_id=claims.taxi)
        record_id = _expense_id(db, claims.taxi)
        current = _page(db, claims, "viewer", records=record_id)
        assert current.records("items").COUNT == 2
        assert db.query(DemoExpense).filter_by(workflow_instance_id=claims.taxi).one().amount == Decimal("12.30")

        change = service_application.start_page_record_action(
            db=db, user_id=editor.user.id, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=record_id, action="edit",
        )
        db.commit()
        prefilled = editor.get_usertasks(change, 1)[0].data
        assert [(row["category"], row["line_amount"]) for row in prefilled["line_items"]] == [("Travel", 10.1), ("Food", 2.2)]
        editor.submit(task_data={**data, "line_items": [prefilled["line_items"][0]]}, workflow_instance_id=change)
        current = _page(db, claims, "viewer", records=record_id)
        assert current.records("items").COUNT == 1
        report = _report(db, claims, "viewer")
        assert {g.group: g.value for g in report.aggregate(report.of_type("chart")[0]).groups} == {"Travel": 10.1, "Food": 42.5}


def test_legacy_claim_contributes_to_report_and_can_be_corrected_as_a_trip(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        old = DemoExpense(title="Train ticket", amount=37, category="Travel", status="open",
                          workflow_instance_id=claims.taxi, action="CREATE")
        db.add(old)
        db.commit()
        editor = claims.user("editor")
        report = _report(db, claims, "editor")
        assert {g.group: g.value for g in report.aggregate(report.of_type("chart")[0]).groups} == {"Travel": 37, "Food": 42.5}
        change = service_application.start_page_record_action(
            db=db, user_id=editor.user.id, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=str(old.id), action="edit",
        )
        db.commit()
        data = editor.get_usertasks(change, 1)[0].data
        assert [(row["item_description"], row["line_amount"], row["category"]) for row in data["line_items"]] == [("Train ticket", 37, "Travel")]
        editor.submit(task_data=trip("Train ticket", 37, "Rail"), workflow_instance_id=change)
        report = _report(db, claims, "viewer")
        assert {g.group: g.value for g in report.aggregate(report.of_type("chart")[0]).groups} == {"Rail": 37, "Food": 42.5}


def test_the_submission_date_narrows_the_report(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        today = datetime.datetime.now(datetime.timezone.utc).date()
        for delta, count in ((-1, 1), (2, 0)):
            report = _report(db, claims, "editor", since=(today + datetime.timedelta(days=delta)).isoformat())
            assert report.aggregate(report.of_type("key_figure")[0]).groups[0].value == count


def test_the_figures_cover_the_claims_the_user_sees(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def figures(user, **values):
            page = _report(db, claims, user, **values)
            return {block.label: page.aggregate(block).groups[0].value for block in page.of_type("key_figure")}

        update_projections(db)
        assert figures("editor") == {"Original claims": 1, "Change requests": 0, "Current total amount": 42.5, "Average trip total": 42.5, "Average original claim duration (hours)": 0}
        # A viewer sees what has been recorded, and the figures count no more than that.
        assert figures("viewer") == {"Original claims": 1, "Change requests": 0, "Current total amount": 42.5, "Average trip total": 42.5, "Average original claim duration (hours)": 0}

        page = _report(db, claims, "editor")
        by_category, per_month = page.of_type("chart")
        assert [(group.group, group.value) for group in page.aggregate(by_category).groups] == [("Food", 42.5)]
        assert [group.value for group in page.aggregate(per_month).groups] == [1]


def test_a_changed_expense_counts_once_in_the_amounts(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor").user.id
        change = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=_expense_id(db, claims.lunch), action="edit")
        db.commit()
        with pytest.raises(ValidationResultContainsErrors):
            claims.user("editor").submit(task_data=trip("Team lunch", -1, "Food"), workflow_instance_id=change)
        claims.user("editor").submit(task_data=trip("Team lunch", 50, "Food", change_reason="Tip on the receipt"), workflow_instance_id=change)

        update_projections(db)
        (expense,) = _page(db, claims, "editor").records("records").ITEMS
        assert (expense.data["title"], expense.data["changes"], expense.data["amount"]) == ("Team lunch", 1, 50)
        detail = _page(db, claims, "viewer", records=expense.key, history=str(change))
        current, = detail.of_type("current_record")
        assert current.record == expense.key and "trip_start" in current.fields
        correction, original = detail.records("history").ITEMS
        assert (original.data["kind"], original.data["amount"]) == ("CREATE", 42.5)
        assert (correction.data["kind"], correction.data["amount"], correction.data["reason"]) == ("UPDATE", 50, "Tip on the receipt")
        form = detail.of_type("task_form")[0].form
        response = service_application.get_page_task_form(
            db=db, user_id=claims.user("viewer").user.id, page_name="demo_expense_records", source_name=form.source,
            params=form.params, instance_id=change, task_id=uuid.UUID(form.task),
        )
        assert response.data["change_reason"] == "Tip on the receipt"

        page = _report(db, claims, "editor")
        figures = {block.label: page.aggregate(block).groups[0].value for block in page.of_type("key_figure")}

        # The change is a claim of its own, but the expense amounts to what it is now.
        assert (figures["Original claims"], figures["Change requests"], figures["Current total amount"], figures["Average trip total"]) == (1, 1, 50, 50)
        claims.user("editor").submit(task_data=trip("Taxi", 12, "Travel"), workflow_instance_id=claims.taxi)
        detail = _page(db, claims, "viewer", records=expense.key, history=str(claims.taxi))
        assert detail.records("history").COUNT == 2
        assert not detail.of_type("task_form")


def test_how_long_a_claim_took_follows_in_the_background(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def runtimes():
            records = _page(db, claims, "editor", records=_expense_id(db, claims.lunch)).records("history")
            return {record.key: record.data["runtime_hours"] for record in records.ITEMS}, [(projection.name, projection.status) for projection in records.projections if projection.name == "demo_expense_facts"]

        # The claims are there at once; what the projection derives is not yet.
        assert runtimes() == ({str(claims.lunch): None}, [("demo_expense_facts", "rebuilding")])

        assert update_projections(db) == {"published": 2}

        assert runtimes() == ({str(claims.lunch): 0}, [("demo_expense_facts", "up_to_date")])


def test_the_demo_projection_fails_for_a_claim_with_the_title_that_asks_for_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        claims.user("editor").submit(task_data=trip(FAILING_TITLE, 1, "Food"), workflow_instance_id=claims.taxi)

        assert update_projections(db) == {"published": 1, "failed": 1}

        records = _page(db, claims, "editor", records=_expense_id(db, claims.taxi)).records("history")
        assert [(projection.name, projection.status) for projection in records.projections if projection.name == "demo_expense_facts"] == [("demo_expense_facts", "updating")]


def test_the_selected_claim_shows_its_course(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        page = _page(db, claims, "editor", records=_expense_id(db, claims.lunch), history=str(claims.lunch))
        (entered,) = page.of_type("task_form")
        assert (entered.form.source, entered.form.instance) == ("demo_expense_claims", str(claims.lunch))


def test_the_page_is_translated_and_closed_to_other_roles(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        db.get(WorkflowUser, claims.user("editor").user.id).locale = "de-DE"
        db.commit()

        page = _page(db, claims, "editor", records=_expense_id(db, claims.lunch))
        assert page.response.title == "Reisekostenabrechnungen"
        assert not page.of_type("tabs")
        described = page.records("history").model
        assert next(field.values for field in described.fields if field.name == "kind") == {"CREATE": "Erstantrag", "UPDATE": "Änderungsantrag"}

        with pytest.raises(PageNotFoundError):
            _page(db, claims, "outsider")


def test_an_editor_can_change_a_recorded_expense_from_its_claim(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor").user.id

        offered = {record.key: [action.key for action in record.actions] for record in _page(db, claims, "editor").records("records").ITEMS}
        assert offered == {_expense_id(db, claims.lunch): ["edit"]}
        assert [record.actions for record in _page(db, claims, "viewer").records("records").ITEMS] == [[]]

        started = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=_expense_id(db, claims.lunch), action="edit")
        db.commit()

        change = claims.user("editor").get_usertasks(started, 1)[0]
        assert (change.data["title"], change.data["line_items"][0]["line_amount"]) == ("Lunch", 42.5)
        # The button of the page is there for who may enter an expense.
        assert [block.label for block in _page(db, claims, "editor").blocks if block.type == "start_workflow"] == ["Start travel expense report"]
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
        claims.user("editor").submit(task_data=trip("Lunch for two", 80, "Food", description=""), workflow_instance_id=started)

        versions = service_application.get_page_record_versions(db=db, user_id=viewer, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=lunch.key).versions
        assert [(version.data["version"], version.data["title"]) for version in versions] == [(1, "Lunch"), (2, "Lunch for two")]


def test_the_demo_area_holds_what_each_user_may_use(db_engine_ctx):
    register_demo_leave()
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)

        def menu(user):
            return [(area.id, area.label, [(entry.kind, entry.label) for entry in area.entries]) for area in service_application.list_areas(db=db, user_id=claims.user(user).user.id)]

        expected = [
            ("demo_leave", "Leave", [("page", "My leave requests"), ("page", "Reports")]),
            ("demo_expenses", "Travel expenses", [("page", "Expense reports"), ("page", "Reports")]),
        ]
        assert menu("editor") == expected
        assert menu("viewer") == expected
        assert menu("outsider") == []
