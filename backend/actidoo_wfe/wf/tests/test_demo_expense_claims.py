# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The demo page end to end: who sees which claims, the course of a claim, the figures and the demo projection."""

import datetime
import uuid

import pytest

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.venusian_scan import scan_modules
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.exceptions import DataSourceRecordNotFoundError, PageNotFoundError, ValidationResultContainsErrors
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.testdata import demo_expenses, demo_leave
from actidoo_wfe.wf.testdata.datamodels import demo_expense_model, demo_leave_model
from actidoo_wfe.wf.testdata.datamodels.demo_expense_model import DemoTravelExpenseClaim, DemoTravelExpenseClaimItem
from actidoo_wfe.wf.tests.helpers.demo_trip import trip
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.fixture(autouse=True)
def _registered(isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs):
    scan_modules(demo_expense_model, demo_expenses)


def _claims(db) -> WorkflowDummy:
    """Two claims of the editor: lunch is recorded, the taxi is still to be entered."""
    claims = WorkflowDummy(
        db_session=db,
        users_with_roles={"editor": ["wf-user", "demo-editor"], "viewer": ["wf-user", "demo-viewer"], "outsider": ["wf-user"], "admin": ["wf-user", "wf-admin"]},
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
    return str(db.query(DemoTravelExpenseClaim.id).filter_by(workflow_instance_id=instance).scalar())


def _report(db, claims, user, **values):
    return render_page(db, "demo_expense_figures", claims.user(user).user.id, **values)


def _filed(db, claims: WorkflowDummy, user: str, data: dict) -> uuid.UUID:
    """A report that this user files; returns its workflow instance."""
    instance = service_application.start_workflow(db=db, name="TestFlowDemoExpenseCreate", user_id=claims.user(user).user.id)
    db.commit()
    claims.user(user).submit(task_data=data, workflow_instance_id=instance)
    return instance


def _count(db, claims: WorkflowDummy, user: str, page: str, source: str, **params) -> int:
    """How many records the source delivers to the user who asks through the page with these parameters."""
    return service_application.get_page_aggregate(
        db=db, user_id=claims.user(user).user.id, page_name=page, source_name=source, params=params, measure="count",
    ).groups[0].value


def _name(claims: WorkflowDummy, user: str) -> str:
    return claims.user(user).user.full_name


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


def test_an_employee_sees_only_their_own_reports(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        train = _expense_id(db, _filed(db, claims, "viewer", trip("Train", 80, "Rail")))
        lunch = _expense_id(db, claims.lunch)

        page = _page(db, claims, "viewer")
        assert [record.key for record in page.records("records").ITEMS] == [train]
        # The checkbox and the column with the person are the department's.
        assert ([block.type for block in page.blocks], "filed_by" in page.block("records").columns) == (["start_workflow", "table"], False)

        # The report of someone else stays closed, whatever the address and the requests carry.
        entered = _page(db, claims, "editor", records=lunch, history=str(claims.lunch)).of_type("task_form")[0].form
        foreign = _page(db, claims, "viewer", mine="false", records=lunch, history=str(claims.lunch))
        assert (foreign.block("records").selected, foreign.of_type("task_form")) == (None, [])
        asked = (("demo_expenses", {"own_only": False}), ("demo_trip_items", {"expense_id": lunch}), ("demo_expense_claims", {"expense_id": lunch, "own_only": False}))
        assert [_count(db, claims, "editor", "demo_expense_records", source, **params) for source, params in asked] == [2, 1, 1]
        assert [_count(db, claims, "viewer", "demo_expense_records", source, **params) for source, params in asked] == [1, 0, 0]
        with pytest.raises(DataSourceRecordNotFoundError):
            service_application.get_page_task_form(
                db=db, user_id=claims.user("viewer").user.id, page_name="demo_expense_records", source_name=entered.source,
                params=entered.params, instance_id=claims.lunch, task_id=uuid.UUID(entered.task),
            )


def test_an_employee_sees_how_the_department_corrected_their_report(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor, viewer = claims.user("editor").user.id, claims.user("viewer").user.id
        train = _expense_id(db, _filed(db, claims, "viewer", trip("Train", 80, "Rail")))
        change = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=train, action="edit")
        db.commit()
        claims.user("editor").submit(task_data=trip("Train", 95, "Rail", change_reason="Seat reservation"), workflow_instance_id=change)
        detail = _page(db, claims, "viewer", records=train, history=str(change))
        correction, original = detail.records("history").ITEMS
        assert (original.data["kind"], original.data["amount"]) == ("CREATE", 80)
        assert (correction.data["kind"], correction.data["amount"], correction.data["reason"]) == ("UPDATE", 95, "Seat reservation")
        form = detail.of_type("task_form")[0].form
        response = service_application.get_page_task_form(
            db=db, user_id=viewer, page_name="demo_expense_records", source_name=form.source,
            params=form.params, instance_id=change, task_id=uuid.UUID(form.task),
        )
        assert response.data["change_reason"] == "Seat reservation"

        # The correction leaves the report with who filed it.
        chain = service_application.get_page_record_versions(db=db, user_id=viewer, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=train).versions
        assert [(version.data["version"], version.data["amount"], version.data["filed_by"]) for version in chain] == [(1, 80, _name(claims, "viewer")), (2, 95, _name(claims, "viewer"))]
        assert [record.data["title"] for record in _page(db, claims, "editor", mine="true").records("records").ITEMS] == ["Lunch"]


def test_a_correction_without_a_server_version_cannot_overwrite_a_report(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor")
        unseeded = service_application.start_workflow(db=db, name="TestFlowDemoExpenseChange", user_id=editor.user.id)
        db.commit()
        with pytest.raises(ValidationResultContainsErrors):
            editor.submit(trip("Lunch", 5, "Food", source_id=_expense_id(db, claims.lunch), source_version=1), unseeded)
        assert _page(db, claims, "editor").records("records").ITEMS[0].data["amount"] == 42.5


def test_stale_correction_cannot_restore_an_old_amount(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor")
        key = _expense_id(db, claims.lunch)
        action = {"db": db, "user_id": editor.user.id, "page_name": "demo_expense_records", "source_name": "demo_expenses", "params": {}, "key": key, "action": "edit"}
        first = service_application.start_page_record_action(**action)
        other = service_application.start_page_record_action(**action)
        db.commit()
        editor.submit(trip("Lunch", 50, "Food"), first)
        with pytest.raises(ValidationResultContainsErrors) as error:
            editor.submit(trip("Lunch", 42.5, "Food", description="Notes", source_version=2), other)
        assert "latest report" in str(error.value.error_schema)
        db.rollback()
        assert editor.get_usertasks(other, 1)[0].data["source_version"] == 1
        history = _page(db, claims, "editor", records=key).records("history").ITEMS
        assert [(r.data["version"], r.data["amount"]) for r in history] == [(2, 50), (1, 42.5)]
        assert db.query(DemoTravelExpenseClaimItem).count() == 2


def test_report_ownership_history_and_totals_survive_workflow_deletion(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        admin = claims.user("admin")
        instance = _filed(db, claims, "viewer", trip("Train", 80, "Rail"))
        key = _expense_id(db, instance)
        change = service_application.start_page_record_action(
            db=db, user_id=claims.user("editor").user.id, page_name="demo_expense_records", source_name="demo_expenses",
            params={}, key=key, action="edit",
        )
        db.commit()
        claims.user("editor").submit(trip("Train", 95, "Rail", change_reason="Reservation"), change)
        for submission in (change, instance):
            service_application.admin_delete_workflow(db, admin.user.id, submission)
            db.commit()

        detail = _page(db, claims, "viewer", records=key, history=str(change))
        assert [(r.data["amount"], r.data["reason"]) for r in detail.records("history").ITEMS] == [(95, "Reservation"), (80, None)]
        assert not detail.of_type("task_form")
        assert detail.records("items").ITEMS[0].data["amount"] == 95
        assert _page(db, claims, "viewer", records=key, history=str(instance)).records("items").ITEMS[0].data["amount"] == 80
        figures = _report(db, claims, "viewer")
        assert figures.aggregate(figures.of_type("key_figure")[2]).groups[0].value == 95
        assert [g.value for g in figures.aggregate(figures.of_type("chart")[0]).groups] == [95]
        assert _page(db, claims, "editor", records=key, mine="true").block("records").selected is None


def test_the_department_sees_every_report_and_with_the_checkbox_its_own(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        train = _expense_id(db, _filed(db, claims, "viewer", trip("Train", 80, "Rail")))

        def reports(user, **values):
            return {record.data["title"]: record.data["filed_by"] for record in _page(db, claims, user, **values).records("records").ITEMS}

        page = _page(db, claims, "editor")
        assert [block.type for block in page.blocks] == ["start_workflow", "checkbox", "table"]
        assert (page.block("mine").model_dump(), page.block("records").columns[:2]) == ({"type": "checkbox", "key": "mine", "label": "Only my reports", "value": False}, ["title", "filed_by"])
        assert reports("editor") == {"Lunch": _name(claims, "editor"), "Train": _name(claims, "viewer")}
        assert reports("editor", mine="true") == {"Lunch": _name(claims, "editor")}
        assert reports("viewer") == {"Train": _name(claims, "viewer")}
        # With the checkbox on, the opened report of someone else closes.
        assert [_page(db, claims, "editor", records=train, mine=mine).block("records").selected for mine in ("false", "true")] == [train, None]


def test_each_claim_version_totals_its_own_items(db_engine_ctx):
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
        current = _page(db, claims, "editor", records=record_id)
        assert current.records("items").COUNT == 2
        assert current.records("history").ITEMS[0].data["amount"] == 12.30
        assert {"amount", "category"}.isdisjoint(DemoTravelExpenseClaim.__table__.c.keys())
        report = _report(db, claims, "editor")
        # Two claims (42.50 and 12.30) with three items in total.
        count, _, total, average, _ = report.of_type("key_figure")
        assert [report.aggregate(block).groups[0].value for block in (count, total, average)] == [2, 54.80, 27.40]

        change = service_application.start_page_record_action(
            db=db, user_id=editor.user.id, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=record_id, action="edit",
        )
        db.commit()
        prefilled = editor.get_usertasks(change, 1)[0].data
        assert [(row["category"], row["line_amount"]) for row in prefilled["line_items"]] == [("Travel", 10.1), ("Food", 2.2)]
        editor.submit(task_data={**data, "line_items": [prefilled["line_items"][0]]}, workflow_instance_id=change)
        current = _page(db, claims, "editor", records=record_id)
        assert current.records("items").COUNT == 1
        assert [row.data["amount"] for row in current.records("history").ITEMS] == [10.10, 12.30]
        chain = service_application.get_page_record_versions(db=db, user_id=editor.user.id, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=record_id)
        assert [version.data["amount"] for version in chain.versions] == [12.30, 10.10]
        report = _report(db, claims, "editor")
        assert {g.group: g.value for g in report.aggregate(report.of_type("chart")[0]).groups} == {"Travel": 10.1, "Food": 42.5}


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

        def per_category(user, **values):
            page = _report(db, claims, user, **values)
            return {group.group: group.value for group in page.aggregate(page.of_type("chart")[0]).groups}

        _filed(db, claims, "viewer", trip("Train", 80, "Rail"))
        update_projections(db)
        lunch = {"Original claims": 1, "Change requests": 0, "Current total amount": 42.5, "Average trip total": 42.5, "Average original claim duration (hours)": 0}
        train = {**lunch, "Current total amount": 80, "Average trip total": 80}
        assert figures("editor") == {**lunch, "Original claims": 2, "Current total amount": 122.5, "Average trip total": 61.25}
        assert per_category("editor") == {"Food": 42.5, "Rail": 80}
        # With the checkbox the department counts its own reports only.
        assert (figures("editor", mine="true"), per_category("editor", mine="true")) == (lunch, {"Food": 42.5})
        # An employee has no checkbox, and the figures cover their own reports whatever the address and the requests carry.
        assert (figures("viewer"), figures("viewer", mine="false"), per_category("viewer")) == (train, train, {"Rail": 80})
        assert _report(db, claims, "viewer").of_type("checkbox") == []
        assert [_count(db, claims, "viewer", "demo_expense_figures", source, own_only=False) for source in ("demo_expense_claims", "demo_trip_categories")] == [1, 1]

        page = _report(db, claims, "editor")
        _, per_month = page.of_type("chart")
        assert [group.value for group in page.aggregate(per_month).groups] == [2]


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
        detail = _page(db, claims, "editor", records=expense.key, history=str(change))
        current, = detail.of_type("current_record")
        assert current.record == expense.key and "trip_start" in current.fields
        # The opened report replaces the list, and is read with what the list was read with.
        assert (detail.block("records").selectable, current.params) == ("detail", {"own_only": False})
        correction, original = detail.records("history").ITEMS
        assert (original.data["kind"], original.data["amount"]) == ("CREATE", 42.5)
        assert (correction.data["kind"], correction.data["amount"], correction.data["reason"]) == ("UPDATE", 50, "Tip on the receipt")
        form = detail.of_type("task_form")[0].form
        response = service_application.get_page_task_form(
            db=db, user_id=editor, page_name="demo_expense_records", source_name=form.source,
            params=form.params, instance_id=change, task_id=uuid.UUID(form.task),
        )
        assert response.data["change_reason"] == "Tip on the receipt"

        page = _report(db, claims, "editor")
        figures = {block.label: page.aggregate(block).groups[0].value for block in page.of_type("key_figure")}

        # The change is a claim of its own, but the expense amounts to what it is now.
        assert (figures["Original claims"], figures["Change requests"], figures["Current total amount"], figures["Average trip total"]) == (1, 1, 50, 50)
        claims.user("editor").submit(task_data=trip("Taxi", 12, "Travel"), workflow_instance_id=claims.taxi)
        detail = _page(db, claims, "editor", records=expense.key, history=str(claims.taxi))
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
        claims.user("editor").submit(task_data=trip(demo_expenses.FAILING_TITLE, 1, "Food"), workflow_instance_id=claims.taxi)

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
        assert (page.response.title, page.block("mine").label) == ("Reisekostenabrechnungen", "Nur meine Abrechnungen")
        assert not page.of_type("tabs")
        described = page.records("history").model
        assert next(field.values for field in described.fields if field.name == "kind") == {"CREATE": "Erstantrag", "UPDATE": "Änderungsantrag"}

        with pytest.raises(PageNotFoundError):
            _page(db, claims, "outsider")


def test_who_reads_a_report_can_correct_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor, viewer = claims.user("editor").user.id, claims.user("viewer").user.id
        action = {"page_name": "demo_expense_records", "source_name": "demo_expenses", "params": {}, "action": "edit"}

        offered = {record.key: [action.key for action in record.actions] for record in _page(db, claims, "editor").records("records").ITEMS}
        assert offered == {_expense_id(db, claims.lunch): ["edit"]}
        # An employee corrects their own report, and not that of someone else.
        train = _expense_id(db, _filed(db, claims, "viewer", trip("Train", 80, "Rail")))
        assert {record.key: [action.key for action in record.actions] for record in _page(db, claims, "viewer").records("records").ITEMS} == {train: ["edit"]}
        own = service_application.start_page_record_action(db=db, user_id=viewer, key=train, **action)
        db.commit()
        assert claims.user("viewer").get_usertasks(own, 1)[0].data["title"] == "Train"
        with pytest.raises(DataSourceRecordNotFoundError):
            service_application.start_page_record_action(db=db, user_id=viewer, key=_expense_id(db, claims.lunch), **action)

        started = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=_expense_id(db, claims.lunch), action="edit")
        db.commit()

        change = claims.user("editor").get_usertasks(started, 1)[0]
        assert (change.data["title"], change.data["line_items"][0]["line_amount"]) == ("Lunch", 42.5)
        # The button of the page is there for who may file a report: the department and every employee.
        for user in ("editor", "viewer"):
            assert [block.label for block in _page(db, claims, user).blocks if block.type == "start_workflow"] == ["Start travel expense report"]


def test_the_expenses_are_records_that_open_with_their_versions(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        claims = _claims(db)
        editor = claims.user("editor").user.id

        page = render_page(db, "demo_expense_records", editor)
        table = page.block("records")
        # The table offers the export and leaves the long description to the opened expense.
        assert (table.export, "description" in table.columns) == (True, False)
        records = page.records("records")
        assert records.data_model == "DemoTravelExpenseClaim"
        (lunch,) = records.ITEMS
        assert (lunch.data["title"], lunch.data["version"], [action.key for action in lunch.actions]) == ("Lunch", 1, ["edit"])

        started = service_application.start_page_record_action(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=lunch.key, action="edit")
        db.commit()
        claims.user("editor").submit(task_data=trip("Lunch for two", 80, "Food", description=""), workflow_instance_id=started)

        versions = service_application.get_page_record_versions(db=db, user_id=editor, page_name="demo_expense_records", source_name="demo_expenses", params={}, key=lunch.key).versions
        assert [(version.data["version"], version.data["title"]) for version in versions] == [(1, "Lunch"), (2, "Lunch for two")]


def test_the_demo_area_holds_what_each_user_may_use(db_engine_ctx):
    scan_modules(demo_leave_model, demo_leave)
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
