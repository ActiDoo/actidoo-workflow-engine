# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import datetime
import uuid
from typing import TYPE_CHECKING

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po
from fastapi.exceptions import RequestValidationError
from sqlalchemy import case, column, func, literal, select, text
from starlette.datastructures import QueryParams

from actidoo_wfe import i18n
from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.venusian_scan import scan_modules
from actidoo_wfe.wf import repository, service_application, service_data_sources
from actidoo_wfe.wf.bff import tables
from actidoo_wfe.wf.cli_i18n import catalog_messages
from actidoo_wfe.wf.exceptions import DataSourceNotFoundError, DataSourceParameterError, DataSourceRecordNotFoundError, DataSourceResourceError
from actidoo_wfe.wf.models import WorkflowInstance, WorkflowInstanceTask, WorkflowInstanceTaskRole, WorkflowUser, workflow_view_instances, workflow_view_user_tasks
from actidoo_wfe.wf.service_data_sources import ActionDef, FieldDef, Resources, data_source_registry, register_data_source, requires_role
from actidoo_wfe.wf.testdata.datamodels import demo_expense_model
from actidoo_wfe.wf.tests.helpers.demo_trip import trip
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

if TYPE_CHECKING:
    # Imported for the editor only, as a project may do.
    from sqlalchemy import Select

    from actidoo_wfe.wf.types import UserRepresentation


FIELDS = [
    FieldDef("id", label="Id"),
    FieldDef("title", label="Title"),
    FieldDef("status", label="Status"),
    FieldDef("created_at", label="Created"),
    FieldDef("has_error", label="Failed"),
    FieldDef("revision", label="Revision"),
]


@pytest.fixture(autouse=True)
def _own_registrations(isolated_data_model_registry, isolated_data_source_registry, isolated_catalogs):
    pass


def _register_instances(name="instances", workflows=("TestFlowBff",), **options):
    """A source that delivers the instances a user started, optionally of one status."""

    @register_data_source(name=name, workflows=list(workflows), key="id", instance_key="id", fields=FIELDS, **options)
    def instances(src, user, *, status: str | None = None):
        view = src.workflow_instances
        query = select(view.c.id, view.c.title, view.c.status, view.c.created_at, view.c.has_error, view.c.revision)
        query = query.where(view.c.created_by_id == user.id)
        if status is not None:
            query = query.where(view.c.status == status)
        return query

    return instances


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"], "ben": ["wf-user"], "admin": ["wf-admin"]})


def _start(db, users: WorkflowDummy, user: str, workflow="TestFlowBff") -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name=workflow, user_id=users.user(user).user.id)
    db.commit()
    return instance_id


def _user(db, users: WorkflowDummy, user: str) -> "UserRepresentation":
    return repository.load_user(db, users.user(user).user.id)


def _records(db, users: WorkflowDummy, user: str, source="instances", params=None, query=""):
    records = service_data_sources.query_records(_user(db, users, user), source, params or {})
    return tables.record_page(db, records, QueryParams(query))


# --- Records ---------------------------------------------------------------


def test_records_carry_the_declared_fields_and_their_description(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        instance_id = _start(db, users, "anna")

        response = _records(db, users, "anna")

        assert response.COUNT == 1
        (record,) = response.ITEMS
        assert record.key == str(instance_id)
        assert record.data["id"] == str(instance_id)
        assert record.data["status"] == "running"
        assert record.data["has_error"] is False
        assert set(record.data) == {field.name for field in FIELDS}

        assert response.model.name == "instances"
        described = {field.name: field for field in response.model.fields}
        assert list(described) == [field.name for field in FIELDS]
        assert (described["id"].type, described["id"].primary_key) == ("string", True)
        assert (described["created_at"].type, described["created_at"].label) == ("datetime", "Created")
        assert (described["has_error"].type, described["revision"].type) == ("boolean", "number")
        assert all(field.sortable and field.filterable for field in response.model.fields)


def test_a_declared_field_that_the_query_leaves_out_is_not_described(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="titles", workflows=["TestFlowBff"], key="id", fields=FIELDS)
        def titles(src, user):
            return select(src.workflow_instances.c.id, src.workflow_instances.c.title, src.workflow_instances.c.cancel_reason)

        _start(db, users, "anna")

        response = _records(db, users, "anna", source="titles")

        assert [field.name for field in response.model.fields] == ["id", "title"]
        # A column without a declared field is not delivered either.
        assert set(response.ITEMS[0].data) == {"id", "title"}


def test_a_user_gets_only_what_the_query_delivers_for_them(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        annas = _start(db, users, "anna")
        _start(db, users, "ben")

        assert [record.key for record in _records(db, users, "anna").ITEMS] == [str(annas)]
        assert _records(db, users, "admin").COUNT == 0


def test_the_workflow_views_are_limited_to_the_declared_workflows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        declared = _start(db, users, "anna")
        _start(db, users, "anna", workflow="TestFlowBasicStart")

        assert [record.key for record in _records(db, users, "anna").ITEMS] == [str(declared)]


def test_a_source_reads_the_instances_a_user_takes_part_in(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "auditor"], "ben": ["wf-user"]})
        anna, ben = users.user("anna").user.id, users.user("ben").user.id

        def instance(name="Claims", *, created_by=None, assigned=None, delegate=None, lane_role=None) -> str:
            """An instance with one task, as stored; the options say how a user takes part in it."""
            instance_id, task_id = uuid.uuid4(), uuid.uuid4()
            with SessionMaker() as seeding, seeding.begin():
                seeding.add(WorkflowInstance(id=instance_id, name=name, lane_mapping={}, data={}, created_by_id=created_by))
                seeding.flush()
                seeding.add(WorkflowInstanceTask(id=task_id, workflow_instance_id=instance_id, state=0, name="Check", assigned_user_id=assigned, assigned_delegate_user_id=delegate))
                seeding.flush()
                if lane_role:
                    seeding.add(WorkflowInstanceTaskRole(workflow_instance_task_id=task_id, name=lane_role))
            return str(instance_id)

        started = instance(created_by=anna)
        assigned = instance(created_by=ben, assigned=anna)
        delegated = instance(created_by=ben, assigned=ben, delegate=anna)
        in_her_lane = instance(created_by=ben, lane_role="auditor")
        instance(created_by=ben, lane_role="approver")
        # She started it, but the source does not declare its workflow.
        instance("Orders", created_by=anna)
        # What follows reads the instances as they are stored now.
        db.commit()

        @register_data_source(name="mine", workflows=["Claims"], key="id", fields=[])
        def mine(src, user):
            return select(src.workflow_instances_of(user).c.id)

        assert {record.key for record in _records(db, users, "anna", source="mine").ITEMS} == {started, assigned, delegated, in_her_lane}
        assert len(_records(db, users, "ben", source="mine").ITEMS) == 4


def test_user_tasks_are_limited_to_the_declared_workflows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="tasks", workflows=["TestFlowBff"], key="id", fields=[FieldDef("task_name"), FieldDef("workflow_name")])
        def tasks(src, user):
            return select(src.user_tasks.c.id, src.user_tasks.c.task_name, src.user_tasks.c.workflow_name)

        _start(db, users, "anna")
        other_workflow = _start(db, users, "anna", workflow="TestFlow_SelectOne")
        assert db.scalar(select(func.count()).select_from(workflow_view_user_tasks).where(workflow_view_user_tasks.c.workflow_instance_id == other_workflow))

        response = _records(db, users, "anna", source="tasks")

        assert {record.data["workflow_name"] for record in response.ITEMS} == {"TestFlowBff"}
        assert {record.data["task_name"] for record in response.ITEMS} == {"Form1"}


def test_records_are_sorted_paged_filtered_and_searched_in_the_database(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        first, second, third = (_start(db, users, "anna") for _ in range(3))
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=second, reason="test")
        db.commit()

        by_key = sorted(str(instance_id) for instance_id in (first, second, third))
        assert [record.key for record in _records(db, users, "anna").ITEMS] == by_key
        assert [record.key for record in _records(db, users, "anna", query="sort=id.desc").ITEMS] == by_key[::-1]

        page = _records(db, users, "anna", query="limit=1&offset=1")
        assert (page.COUNT, [record.key for record in page.ITEMS]) == (3, by_key[1:2])

        cancelled = _records(db, users, "anna", query="f_status=cancelled")
        assert (cancelled.COUNT, [record.key for record in cancelled.ITEMS]) == (1, [str(second)])

        found = _records(db, users, "anna", query="search=cancel")
        assert [record.key for record in found.ITEMS] == [str(second)]
        assert _records(db, users, "anna", query="search=nothing-like-this").COUNT == 0


def test_a_number_filter_takes_zero_as_a_value(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        first, second, _ = (_start(db, users, "anna") for _ in range(3))

        @register_data_source(name="balances", workflows=["TestFlowBff"], key="id", fields=[FieldDef("balance")])
        def balances(src, user):
            view = src.workflow_instances
            return select(view.c.id, case((view.c.id == first, -1), (view.c.id == second, 0), else_=1).label("balance"))

        def found(query):
            return sorted(record.data["balance"] for record in _records(db, users, "anna", source="balances", query=query).ITEMS)

        assert found("") == [-1, 0, 1]
        assert found("f_balance_eq=0") == [0]
        assert found("f_balance_geq=0") == [0, 1]
        assert found("f_balance_leq=0") == [-1, 0]


def test_sorting_by_an_undeclared_column_is_rejected(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()

        with pytest.raises(RequestValidationError):
            _records(db, users, "anna", query="sort=cancel_reason.asc")


def test_filtering_by_an_undeclared_column_is_rejected(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()

        with pytest.raises(DataSourceParameterError) as refused:
            _records(db, users, "anna", query="f_cancel_reason=test")
        assert [error["loc"] for error in refused.value.errors] == [("f_cancel_reason",)]


def test_the_filter_of_a_field_with_declared_values_takes_one_value_whole(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        first, _ = (_start(db, users, "anna") for _ in range(2))

        @register_data_source(name="coded", workflows=["TestFlowBff"], key="id", fields=[FieldDef("state", values={"active": "Active", "inactive": "Inactive"})])
        def coded(src, user):
            view = src.workflow_instances
            return select(view.c.id, case((view.c.id == first, "active"), else_="inactive").label("state"))

        def found(query):
            return sorted(record.data["state"] for record in _records(db, users, "anna", source="coded", query=query).ITEMS)

        assert found("f_state=active") == ["active"]
        # The search still finds a part of a value.
        assert found("search=active") == ["active", "inactive"]


def test_a_source_joins_the_data_models_it_declares(db_engine_ctx):
    scan_modules(demo_expense_model)
    with db_engine_ctx():
        db = SessionLocal()
        workflow = WorkflowDummy(
            db_session=db,
            users_with_roles={"editor": ["wf-user", "demo-editor"]},
            workflow_name="TestFlowDemoExpenseCreate",
            start_user="editor",
        )
        workflow.user("editor").submit(task_data=trip("Lunch", 42.5, "Food"), workflow_instance_id=workflow.workflow_instance_id)

        @register_data_source(
            name="claims",
            workflows=["TestFlowDemoExpenseCreate"],
            data_models=["DemoTravelExpenseClaim", "DemoTravelExpenseClaimItem"],
            key="id",
            fields=[FieldDef("title"), FieldDef("amount", format="currency:EUR")],
        )
        def claims(src, user):
            instances, claims = src.workflow_instances, src.model("DemoTravelExpenseClaim")
            items = src.model("DemoTravelExpenseClaimItem")
            return (
                select(instances.c.id, claims.c.title, func.sum(items.c.amount).label("amount"))
                .join_from(instances, claims, claims.c.workflow_instance_id == instances.c.id)
                .join_from(claims, items)
                .group_by(instances.c.id, claims.c.title)
            )

        response = _records(db, workflow, "editor", source="claims")

        (record,) = response.ITEMS
        assert record.key == str(workflow.workflow_instance_id)
        assert record.data == {"title": "Lunch", "amount": 42.5}
        amount = response.model.fields[1]
        assert (amount.type, amount.format) == ("decimal", "currency:EUR")


def test_labels_come_from_the_catalog_of_the_source(db_engine_ctx, tmp_path):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        po = tmp_path / "locales" / "de" / "LC_MESSAGES" / "demo.po"
        po.parent.mkdir(parents=True)
        catalog = Catalog(locale="de")
        catalog.add(id="Status", string="Zustand")
        catalog.add(id="My workflows", string="Meine Workflows")
        with open(po, "wb") as f:
            write_po(f, catalog)
        i18n.register_catalog("demo", tmp_path)
        _register_instances(label="My workflows", catalog="demo")
        db.get(WorkflowUser, users.user("anna").user.id).locale = "de-DE"
        db.commit()

        model = _records(db, users, "anna").model

        assert model.label == "Meine Workflows"
        labels = {field.name: field.label for field in model.fields}
        assert (labels["status"], labels["title"]) == ("Zustand", "Title")


def test_a_field_gives_its_values_labels_from_the_catalog(db_engine_ctx, tmp_path):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        po = tmp_path / "locales" / "de" / "LC_MESSAGES" / "demo.po"
        po.parent.mkdir(parents=True)
        catalog = Catalog(locale="de")
        catalog.add(id="Running", string="Läuft")
        with open(po, "wb") as f:
            write_po(f, catalog)
        i18n.register_catalog("demo", tmp_path)

        @register_data_source(name="labelled", catalog="demo", workflows=["TestFlowBff"], key="id", fields=[FieldDef("id"), FieldDef("status", values={"running": "Running", "completed": "Done"})])
        def labelled(src, user):
            return select(src.workflow_instances.c.id, src.workflow_instances.c.status)

        _start(db, users, "anna")
        db.get(WorkflowUser, users.user("anna").user.id).locale = "de-DE"
        db.commit()

        response = _records(db, users, "anna", source="labelled")

        # The record keeps the stored value; its label travels with the description of the field.
        assert response.ITEMS[0].data["status"] == "running"
        values = {field.name: field.values for field in response.model.fields}
        assert values == {"id": None, "status": {"running": "Läuft", "completed": "Done"}}


# --- Parameters ------------------------------------------------------------


def test_parameters_reach_the_function_validated(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        _start(db, users, "anna")

        assert _records(db, users, "anna", params={"status": "running"}).COUNT == 1
        assert _records(db, users, "anna", params={"status": "completed"}).COUNT == 0

        with pytest.raises(DataSourceParameterError) as wrong_type:
            _records(db, users, "anna", params={"status": 5})
        assert wrong_type.value.errors[0]["loc"] == ("status",)

        with pytest.raises(DataSourceParameterError) as unknown:
            _records(db, users, "anna", params={"state": "running"})
        assert unknown.value.errors[0]["loc"] == ("state",)


def test_a_day_given_as_a_parameter_compares_with_a_time(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="started_since", workflows=["TestFlowBff"], key="id", fields=[])
        def started_since(src, user, *, day: datetime.datetime):
            view = src.workflow_instances
            return select(view.c.id).where(view.c.created_at >= day)

        _start(db, users, "anna")
        today = datetime.datetime.now(datetime.timezone.utc).date()

        # A consumer sends the day as text; it stands for the moment it begins.
        assert _records(db, users, "anna", source="started_since", params={"day": (today - datetime.timedelta(days=1)).isoformat()}).COUNT == 1
        assert _records(db, users, "anna", source="started_since", params={"day": (today + datetime.timedelta(days=2)).isoformat()}).COUNT == 0


def test_an_unknown_source_is_reported(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        with pytest.raises(DataSourceNotFoundError):
            _records(db, users, "anna", source="missing")


# --- Declared resources ----------------------------------------------------


def _failing_source(build_query, **declared):
    declared.setdefault("workflows", ["TestFlowBff"])

    @register_data_source(name="failing", key="id", fields=[], **declared)
    def failing(src, user):
        return build_query(src)


@pytest.mark.parametrize(
    ("build_query", "message"),
    [
        (lambda src: select(WorkflowUser.id, WorkflowUser.email), "reads 'workflow_users'"),
        (lambda src: select(src.workflow_instances.c.id).where(WorkflowUser.id == src.workflow_instances.c.created_by_id), "reads 'workflow_users'"),
        (lambda src: select(workflow_view_instances.c.id), "reads 'workflow_view_instances'"),
        (lambda src: select(src.workflow_instances.c.id).where(text("1 = 1")), "SQL written as text"),
        (lambda src: text("SELECT id FROM workflow_users"), "must return a select"),
        (lambda src: select(src.model("DemoTravelExpenseClaim").c.id), "does not declare the data model 'DemoTravelExpenseClaim'"),
        (lambda src: select(src.workflow_instances.c.title), "no column 'id'"),
    ],
)
def test_a_query_reading_something_undeclared_is_rejected(db_engine_ctx, build_query, message):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _failing_source(build_query)

        with pytest.raises(DataSourceResourceError, match=message):
            _records(db, users, "anna", source="failing")


def test_the_workflow_views_need_declared_workflows(db_engine_ctx):
    scan_modules(demo_expense_model)
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _failing_source(lambda src: select(src.workflow_instances.c.id), workflows=[], data_models=["DemoTravelExpenseClaim"])

        with pytest.raises(DataSourceResourceError, match="declares no workflows"):
            _records(db, users, "anna", source="failing")


def test_counting_and_exists_are_no_text(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="counts", workflows=["TestFlowBff"], key="status", fields=[FieldDef("status"), FieldDef("instances")])
        def counts(src, user):
            view = src.workflow_instances
            return select(view.c.status, func.count().label("instances")).group_by(view.c.status)

        _start(db, users, "anna")
        _start(db, users, "ben")

        (record,) = _records(db, users, "anna", source="counts").ITEMS
        assert (record.key, record.data) == ("running", {"status": "running", "instances": 2})


# --- Single records and instances ------------------------------------------


def test_a_record_exists_only_for_who_the_query_delivers_it_to(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        instance_id = _start(db, users, "anna")

        def has_record(user, key, params=None):
            return service_data_sources.find_record(db=db, user=_user(db, users, user), source_name="instances", params=params or {}, key=key) is not None

        assert has_record("anna", str(instance_id)) is True
        assert has_record("ben", str(instance_id)) is False
        assert has_record("anna", str(instance_id), params={"status": "completed"}) is False
        assert has_record("anna", str(uuid.uuid4())) is False
        assert has_record("anna", "no-uuid") is False


def test_an_instance_is_delivered_only_with_a_declared_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_instances()
        instance_id = _start(db, users, "anna")
        other_workflow = _start(db, users, "anna", workflow="TestFlowBasicStart")

        # Its query hands out an id of its own choosing as the instance of every record.
        @register_data_source(name="forged", workflows=["TestFlowBff"], key="id", instance_key="instance_id", fields=[])
        def forged(src, user):
            return select(src.workflow_instances.c.id, literal(other_workflow).label("instance_id"))

        def delivers(user, source, instance):
            return service_data_sources.source_course(db=db, user=_user(db, users, user), source_name=source, params={}, instance_id=instance) is not None

        assert delivers("anna", "instances", instance_id) is True
        assert delivers("ben", "instances", instance_id) is False
        assert delivers("anna", "instances", other_workflow) is False
        assert delivers("anna", "forged", other_workflow) is False


# --- Follow-up workflows ---------------------------------------------------


def _register_with_actions():
    """The instances a user started. A running one can be cancelled; auditors can audit any."""

    @register_data_source(
        name="acting",
        workflows=["TestFlowBff"],
        key="id",
        fields=FIELDS,
        catalog=None,
        actions=[
            ActionDef(key="stop", label="Stop", target="TestFlow_SelectOne", row_filter=lambda query, db, user: query.where(column("status") == "running")),
            ActionDef(key="audit", label="Audit", target="TestFlowBasicStart", row_filter=requires_role("auditor"), payload=lambda record: {"title": record.title, "state": record.status}),
            ActionDef(key="note", label="Note", target="TestFlowBasicStart"),
        ],
    )
    def acting(src, user):
        view = src.workflow_instances
        return select(view.c.id, view.c.title, view.c.status).where(view.c.created_by_id == user.id)


def test_a_record_offers_the_actions_its_filter_admits(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"], "ben": ["wf-user", "auditor"], "admin": ["wf-admin"]})
        _register_with_actions()
        running = _start(db, users, "anna")
        cancelled = _start(db, users, "anna")
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=cancelled, reason="test")
        bens = _start(db, users, "ben")
        db.commit()

        _register_instances()

        response = _records(db, users, "anna", source="acting")

        offered = {record.key: [action.key for action in record.actions] for record in response.ITEMS}
        assert offered == {str(running): ["stop", "note"], str(cancelled): ["note"]}
        assert response.model.has_actions is True
        stop = response.ITEMS[0].actions[0] if response.ITEMS[0].key == str(running) else response.ITEMS[1].actions[0]
        assert (stop.key, stop.label, stop.target) == ("stop", "Stop", "TestFlow_SelectOne")
        # ben is an auditor, so his record offers the audit as well.
        assert [action.key for action in _records(db, users, "ben", source="acting").ITEMS[0].actions] == ["stop", "audit", "note"]
        assert _records(db, users, "ben", source="acting").ITEMS[0].key == str(bens)
        assert _records(db, users, "anna").model.has_actions is False


def test_an_action_provides_its_workflow_and_data_from_the_record(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = WorkflowDummy(db_session=db, users_with_roles={"ben": ["wf-user", "auditor"]})
        _register_with_actions()
        instance_id = _start(db, users, "ben")
        ben = _user(db, users, "ben")

        def start(action):
            return service_data_sources.record_action(db=db, user=ben, source_name="acting", params={}, key=str(instance_id), action_key=action)

        title = db.scalar(select(workflow_view_instances.c.title).where(workflow_view_instances.c.id == instance_id))
        assert start("audit") == ("TestFlowBasicStart", {"title": title, "state": "running"})
        assert start("note") == ("TestFlowBasicStart", {"source_id": str(instance_id)})


def test_an_action_is_not_found_unless_the_record_is_delivered_and_offers_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"], "ben": ["wf-user", "auditor"], "admin": ["wf-admin"]})
        _register_with_actions()
        annas = _start(db, users, "anna")
        cancelled = _start(db, users, "anna")
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=cancelled, reason="test")
        db.commit()

        def start(user, key, action):
            return service_data_sources.record_action(db=db, user=_user(db, users, user), source_name="acting", params={}, key=key, action_key=action)

        refused = [
            ("ben", str(annas), "note"),  # someone else's record
            ("anna", str(uuid.uuid4()), "note"),  # no such record
            ("anna", "no-key", "note"),
            ("anna", str(annas), "missing"),  # no such action
            ("anna", str(annas), "audit"),  # the filter of the action: anna is no auditor
            ("anna", str(cancelled), "stop"),  # the filter of the action: not running
        ]
        for user, key, action in refused:
            with pytest.raises(DataSourceRecordNotFoundError):
                start(user, key, action)
        assert start("anna", str(annas), "stop") == ("TestFlow_SelectOne", {"source_id": str(annas)})


def test_an_action_does_not_start_for_a_key_that_names_several_records(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users, "anna")
        seeded = []

        # A defective source: it delivers every instance twice, and only one of the two offers the action.
        @register_data_source(
            name="doubled",
            workflows=["TestFlowBff"],
            key="id",
            fields=FIELDS,
            actions=[
                ActionDef(
                    key="stop",
                    label="Stop",
                    target="TestFlow_SelectOne",
                    row_filter=lambda query, db, user: query.where(column("status") == "running"),
                    payload=lambda record: seeded.append(record) or {},
                )
            ],
        )
        def doubled(src, user):
            view = src.workflow_instances
            return select(view.c.id, literal("archived").label("status")).union_all(select(view.c.id, view.c.status))

        with pytest.raises(DataSourceResourceError, match="Data source 'doubled': several records share one value of the key 'id'."):
            service_data_sources.record_action(db=db, user=_user(db, users, "anna"), source_name="doubled", params={}, key=str(instance_id), action_key="stop")
        assert seeded == []


def test_the_filter_of_an_action_reads_only_what_the_source_declares(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(
            name="peeking",
            workflows=["TestFlowBff"],
            key="id",
            fields=[],
            actions=[ActionDef(key="peek", label="Peek", target="TestFlowBff", row_filter=lambda query, db, user: query.where(WorkflowUser.email == "x"))],
        )
        def peeking(src, user):
            return select(src.workflow_instances.c.id)

        _start(db, users, "anna")

        with pytest.raises(DataSourceResourceError, match="reads 'workflow_users'"):
            _records(db, users, "anna", source="peeking")


# --- Registration ----------------------------------------------------------


def _query(src, user):
    return select(src.workflow_instances.c.id)


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"name": "my source", "workflows": ["TestFlowBff"]}, "starts with a letter"),
        ({"name": "empty"}, "declare the workflows, the data models or the projections"),
        ({"name": "orphan", "data_models": ["DemoTravelExpenseClaim"], "instance_key": "id"}, "instance_key needs the workflows"),
        ({"name": "forms", "workflows": ["TestFlowBff"], "task_data": True}, "task_data needs instance_key"),
        ({"name": "twice", "workflows": ["TestFlowBff"], "fields": [FieldDef("id"), FieldDef("id")]}, "declared twice"),
        ({"name": "file", "workflows": ["TestFlowBff"], "fields": [FieldDef("x", type="file")]}, "the file field 'x' needs the data model"),
        ({"name": "keyless", "workflows": ["TestFlowBff"], "key": None}, "name the key"),
        (
            {"name": "acts", "workflows": ["TestFlowBff"], "actions": [ActionDef(key="go", label="Go", target="A"), ActionDef(key="go", label="Again", target="B")]},
            "action key is declared twice",
        ),
    ],
)
def test_an_invalid_declaration_fails_at_registration(declaration, message):
    declaration = {"key": "id", "fields": [], **declaration}

    with pytest.raises(ValueError, match=message):
        register_data_source(**declaration)(_query)

    assert data_source_registry.all() == []


def test_the_function_declares_its_parameters_as_typed_keyword_arguments():
    register = register_data_source(name="signature", workflows=["TestFlowBff"], key="id", fields=[])

    def positional_parameter(src, user, status):
        return _query(src, user)

    def untyped_parameter(src, user, *, status=None):
        return _query(src, user)

    def open_parameters(src, user, **parameters):
        return _query(src, user)

    with pytest.raises(TypeError, match="keyword-only"):
        register(positional_parameter)
    with pytest.raises(TypeError, match="'status' needs a type"):
        register(untyped_parameter)
    with pytest.raises(TypeError, match="keyword-only"):
        register(open_parameters)


def test_only_the_types_of_the_parameters_have_to_exist_at_runtime():
    @register_data_source(name="hinted", workflows=["TestFlowBff"], key="id", fields=[])
    def hinted(src: Resources, user: "UserRepresentation", *, status: "str | None" = None) -> "Select":
        return _query(src, user)

    assert list(data_source_registry.get("hinted").parameters.model_fields) == ["status"]


def test_the_type_of_the_resources_names_what_a_function_can_use():
    def public(declared: type) -> set[str]:
        return {name for name in vars(declared) if not name.startswith("_")}

    assert public(Resources) == {"workflow_instances", "user_tasks", "workflow_instances_of", "model", "projection", "projection_state"}


def test_a_source_grants_task_data_only_when_it_says_so():
    register_data_source(name="plain", workflows=["TestFlowBff"], key="id", instance_key="id", fields=[])(_query)
    register_data_source(name="open", workflows=["TestFlowBff"], key="id", instance_key="id", task_data=True, fields=[])(_query)

    assert (data_source_registry.get("plain").task_data, data_source_registry.get("open").task_data) == (False, True)


def test_a_catalog_is_told_the_labels_of_the_sources_that_name_it():
    register_data_source(
        name="named",
        label="Orders",
        catalog="sales",
        workflows=["TestFlowBff"],
        key="id",
        fields=[FieldDef("id"), FieldDef("title", label="Title"), FieldDef("status", label="State", values={"running": "Running"})],
        actions=[ActionDef(key="go", label="Approve", target="TestFlowBff")],
    )(_query)
    register_data_source(name="other", label="Tasks", catalog="hr", workflows=["TestFlowBff"], key="id", fields=[FieldDef("title", label="Task")])(_query)
    register_data_source(name="bare", label="Plain", workflows=["TestFlowBff"], key="id", fields=[])(_query)

    assert [message for message in catalog_messages("sales") if message] == ["Orders", "Title", "State", "Running", "Approve"]
    assert catalog_messages("unknown") == []


def test_a_name_belongs_to_one_function():
    register = register_data_source(name="taken", workflows=["TestFlowBff"], key="id", fields=[])
    register(_query)
    # Registering the same function again is what a re-imported module does.
    register(_query)

    with pytest.raises(ValueError, match="already registered"):
        register(lambda src, user: _query(src, user))


def test_what_a_source_names_is_checked_once_everything_is_registered(tmp_path):
    register_data_source(
        name="unknown",
        workflows=["Missing"],
        data_models=["Nothing"],
        projections=["nothing_derived"],
        key="id",
        fields=[],
        catalog="nowhere",
        actions=[ActionDef(key="go", label="Go", target="Missing")],
    )(_query)
    scan_modules(demo_expense_model)
    i18n.register_catalog("known", tmp_path)
    register_data_source(name="known", workflows=["TestFlowBff"], data_models=["DemoTravelExpenseClaim"], key="id", fields=[], catalog="known")(_query)

    errors = data_source_registry.validate(workflow_exists=lambda name: name == "TestFlowBff")

    assert errors == [
        "Data source 'unknown' declares the unknown workflow 'Missing'.",
        "Data source 'unknown' declares the unknown data model 'Nothing'.",
        "Data source 'unknown' declares the unknown projection 'nothing_derived'.",
        "Data source 'unknown' action 'go' targets the unknown workflow 'Missing'.",
        "Data source 'unknown' names the unknown catalog 'nowhere'.",
    ]
