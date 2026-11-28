# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from alembic import command
from alembic.config import Config
from sqlalchemy import column, create_mock_engine, func, inspect, select, table, text

from actidoo_wfe.alembic.versions.b73f4c9a602e_workflow_views import create_workflow_views
from actidoo_wfe.constants import ALEMBIC_PATH
from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.models import WorkflowUser, workflow_view_instances, workflow_view_user_tasks
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


def _start(db) -> WorkflowDummy:
    return WorkflowDummy(
        db_session=db,
        users_with_roles={"admin": ["wf-admin"], "initiator": ["wf-user"]},
        workflow_name="TestFlowBff",
        start_user="initiator",
    )


def _rows(query):
    """What a reader in a session of its own gets, i.e. the committed state."""
    with SessionMaker() as session:
        return session.execute(query).mappings().all()


def _full_name(user_id) -> str:
    with SessionMaker() as session:
        return session.scalar(select(WorkflowUser.full_name).where(WorkflowUser.id == user_id))


def _instance(workflow: WorkflowDummy):
    (row,) = _rows(select(workflow_view_instances).where(workflow_view_instances.c.id == workflow.workflow_instance_id))
    return row


def _user_tasks(workflow: WorkflowDummy):
    return _rows(
        select(workflow_view_user_tasks)
        .where(workflow_view_user_tasks.c.workflow_instance_id == workflow.workflow_instance_id)
        .order_by(workflow_view_user_tasks.c.position),
    )


def test_instance_view_shows_a_running_workflow_instance(db_engine_ctx):
    with db_engine_ctx():
        workflow = _start(SessionLocal())
        initiator_id = workflow.user("initiator").user.id

        instance = _instance(workflow)

        assert instance["workflow_name"] == "TestFlowBff"
        assert instance["status"] == "running"
        assert instance["has_error"] is False
        assert instance["ended_at"] is None
        assert instance["created_by_id"] == initiator_id
        assert instance["created_by_name"] == _full_name(initiator_id)
        assert instance["revision"] >= 1


def test_instance_view_reports_who_cancelled_and_why(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)
        admin_id = workflow.user("admin").user.id

        service_application.admin_cancel_workflow(db=db, user_id=admin_id, workflow_instance_id=workflow.workflow_instance_id, reason="started by mistake")
        db.commit()

        instance = _instance(workflow)
        assert instance["status"] == "cancelled"
        assert instance["ended_at"] is not None
        assert instance["cancelled_by_id"] == admin_id
        assert instance["cancel_reason"] == "started by mistake"


def test_user_task_view_lists_the_tasks_the_instance_reached(db_engine_ctx):
    with db_engine_ctx():
        workflow = _start(SessionLocal())
        initiator_id = workflow.user("initiator").user.id

        # The second form is predicted, but the instance has not reached it yet.
        (form1,) = _user_tasks(workflow)
        assert (form1["task_name"], form1["status"]) == ("Form1", "ready")
        assert form1["workflow_name"] == "TestFlowBff"
        assert form1["ready_at"] is not None
        assert form1["completed_at"] is None

        workflow.user("initiator").submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)

        form1, form2 = _user_tasks(workflow)
        assert (form1["task_name"], form1["status"]) == ("Form1", "completed")
        assert form1["completed_by_user_id"] == initiator_id
        assert form1["completed_by_user_name"] == _full_name(initiator_id)
        assert form1["completed_at"] is not None
        assert (form2["task_name"], form2["status"]) == ("Form2", "ready")


def test_a_completed_instance_has_its_end_time_and_only_completed_tasks(db_engine_ctx):
    with db_engine_ctx():
        workflow = _start(SessionLocal())
        initiator = workflow.user("initiator")
        initiator.submit(task_data=FORM1_DATA, workflow_instance_id=workflow.workflow_instance_id)
        initiator.assign_submit(workflow_instance_id=workflow.workflow_instance_id, task_data={"confirmation": "ok"})
        workflow.assert_completed()

        instance = _instance(workflow)
        assert (instance["status"], instance["has_error"]) == ("completed", False)
        assert instance["ended_at"] is not None
        assert [task["status"] for task in _user_tasks(workflow)] == ["completed", "completed"]


def test_an_open_user_task_of_a_cancelled_instance_is_cancelled(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        workflow = _start(db)

        service_application.admin_cancel_workflow(db=db, user_id=workflow.user("admin").user.id, workflow_instance_id=workflow.workflow_instance_id, reason="started by mistake")
        db.commit()

        (form1,) = _user_tasks(workflow)
        assert (form1["task_name"], form1["status"]) == ("Form1", "cancelled")
        assert form1["ready_at"] is not None
        assert form1["completed_at"] is None


def test_a_failed_task_sets_the_error_flag_and_leaves_the_status(db_engine_ctx):
    with db_engine_ctx():
        workflow = _start(SessionLocal())
        workflow.user("initiator").submit(task_data={**FORM1_DATA, "trigger_error": True}, workflow_instance_id=workflow.workflow_instance_id)

        instance = _instance(workflow)
        assert (instance["status"], instance["has_error"]) == ("running", True)


def test_the_views_are_merged_into_the_query_that_reads_them(db_engine_ctx):
    """A view that MySQL materializes first would read every row of the tables for each query."""
    with db_engine_ctx(), SessionMaker() as session:
        for view in (workflow_view_instances, workflow_view_user_tasks):
            plan = session.execute(text(f"EXPLAIN SELECT * FROM {view.name} WHERE workflow_name = 'TestFlowBff'")).mappings().all()
            assert plan
            assert all(not (step["table"] or "").startswith("<derived") for step in plan), plan


def test_workflow_views_follow_the_alembic_revision(db_engine_ctx):
    with db_engine_ctx():
        engine = SessionMaker.kw["bind"]
        config = Config(attributes={"engine": engine})
        config.set_main_option("script_location", str(ALEMBIC_PATH))
        views = (workflow_view_instances, workflow_view_user_tasks)

        def check_views():
            inspector = inspect(engine)
            metadata_views = table("VIEWS", column("TABLE_NAME"), column("TABLE_SCHEMA"), column("SECURITY_TYPE"), schema="information_schema")
            security_query = select(metadata_views.c.TABLE_NAME, metadata_views.c.SECURITY_TYPE).where(metadata_views.c.TABLE_SCHEMA == func.database())
            with engine.connect() as connection:
                security_modes = dict(connection.execute(security_query).all())
            for view in views:
                assert [c["name"] for c in inspector.get_columns(view.name)] == list(view.c.keys())
                assert security_modes[view.name] == "INVOKER"

        check_views()  # fresh schema, stamped at head
        command.downgrade(config, "f6a2c8e4b1d7")
        assert {view.name for view in views}.isdisjoint(inspect(engine).get_view_names())
        command.upgrade(config, "head")
        check_views()


def test_workflow_views_compile_for_postgresql():
    statements = []

    def collect(statement, parameters=None):
        statements.append(str(statement.compile(dialect=engine.dialect)))

    engine = create_mock_engine("postgresql://", collect)
    create_workflow_views(engine)

    instances, tasks = statements
    for name, sql in ((workflow_view_instances.name, instances), (workflow_view_user_tasks.name, tasks)):
        assert sql.startswith(f"CREATE OR REPLACE VIEW {name} WITH (security_invoker = true) AS SELECT")
    assert "t.manual = true" in tasks
