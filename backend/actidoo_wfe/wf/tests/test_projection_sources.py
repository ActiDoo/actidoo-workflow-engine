# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""A data source that reads a projection: its rows, and how current they are."""

import uuid

import pytest
import sqlalchemy.types as ty
from sqlalchemy import select, update
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import repository, repository_projection, service_application, service_data_sources, service_projections
from actidoo_wfe.wf.bff import tables
from actidoo_wfe.wf.exceptions import DataSourceResourceError
from actidoo_wfe.wf.models import DataProjectionState, ProjectionMixin, WorkflowUser, extension_model_base
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")


class SourceFact(TestBase, ProjectionMixin):
    _ext_table = "source_fact"
    status: Mapped[str | None] = mapped_column(ty.String(20), nullable=True)


class SourceStep(TestBase, ProjectionMixin):
    _ext_table = "source_step"


class SourceStarter(TestBase, ProjectionMixin):
    _ext_table = "source_starter"
    started_by: Mapped[str] = mapped_column(ty.String(36))
    name_then: Mapped[str | None] = mapped_column(ty.String(255), nullable=True)


# Set by a test to make the projection fail.
_broken: list = []


@pytest.fixture(autouse=True)
def _registrations(isolated_projection_registry, isolated_data_source_registry, isolated_catalogs):
    @register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[SourceFact])
    def facts(state):
        if _broken:
            raise RuntimeError("no fact today")
        return [SourceFact(row_key="instance", status=state.status)]

    register_projection(name="steps", workflow="TestFlowBff", revision=1, tables=[SourceStep, TestBaseNote])(lambda state: [])

    @register_data_source(name="fact_list", projections=["facts"], key="workflow_instance_id", fields=[FieldDef("status"), FieldDef("projected"), FieldDef("definition")])
    def fact_list(src, user):
        fact, state = src.projection("facts"), src.projection_state("facts")
        return select(fact.c.workflow_instance_id, fact.c.status, state.c.status.label("projected"), state.c.processed_projection_revision.label("definition")).join(
            state, state.c.workflow_instance_id == fact.c.workflow_instance_id
        )

    yield
    _broken.clear()


class TestBaseNote(TestBase, ProjectionMixin):
    _ext_table = "source_note"


def _users(db) -> WorkflowDummy:
    for model in (SourceFact, SourceStep, SourceStarter, TestBaseNote):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"], "admin": ["wf-admin"]})


def _start(db, users: WorkflowDummy) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
    db.commit()
    return instance_id


def _records(db, users: WorkflowDummy, source="fact_list"):
    stored = repository.load_user(db, users.user("anna").user.id)
    response = tables.record_page(db, service_data_sources.query_records(stored, source, {}), {})
    db.rollback()
    return response


def _shown(response) -> tuple[list[dict], list[tuple]]:
    return [record.data for record in response.ITEMS], [(projection.name, projection.status) for projection in response.projections]


def test_the_records_of_a_projection_tell_how_current_it_is(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)

        # The projection is new: until its rows are built there is nothing to read.
        service_projections.sync_projections(db)
        assert _shown(_records(db, users)) == ([], [("facts", "rebuilding")])

        service_projections.sweep(db)
        response = _records(db, users)
        assert (response.ITEMS[0].key, _shown(response)) == (str(instance_id), ([{"status": "running", "projected": "current", "definition": 1}], [("facts", "up_to_date")]))

        # A change is stored at once and shown by the projection a little later.
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=instance_id, reason="test")
        db.commit()
        assert _shown(_records(db, users)) == ([{"status": "running", "projected": "pending", "definition": 1}], [("facts", "updating")])

        service_projections.sweep(db)
        assert _shown(_records(db, users)) == ([{"status": "cancelled", "projected": "current", "definition": 1}], [("facts", "up_to_date")])


def test_a_projection_that_failed_for_an_instance_is_not_up_to_date(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        service_projections.sync_projections(db)
        _broken.append(True)
        for _ in range(3):
            service_projections.sweep(db)
            # As if the time until the next attempt had passed.
            db.execute(update(DataProjectionState).values(next_attempt_at=repository_projection._now()))
            db.commit()

        with SessionMaker() as session:
            assert session.get(DataProjectionState, (instance_id, "facts")).status == "failed"
        # Nobody works on it any more, but its rows are not what was stored either.
        assert _shown(_records(db, users)) == ([], [("facts", "updating")])


def test_a_projected_user_id_outlasts_a_renaming_and_the_source_reads_the_name_of_today(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        anna = users.user("anna").user.id
        register_projection(name="starters", workflow="TestFlowBff", revision=1, tables=[SourceStarter])(
            lambda state: [SourceStarter(row_key="instance", started_by=str(state.created_by_id), name_then=state.created_by_name)]
        )

        @register_data_source(name="starter_list", workflows=["TestFlowBff"], projections=["starters"], key="workflow_instance_id", fields=[FieldDef("started_by"), FieldDef("name_then"), FieldDef("name_now")])
        def starter_list(src, user):
            starter, instances = src.projection("starters"), src.workflow_instances
            return select(starter.c.workflow_instance_id, starter.c.started_by, starter.c.name_then, instances.c.created_by_name.label("name_now")).join(
                instances, instances.c.id == starter.c.workflow_instance_id
            )

        def shown() -> dict:
            return _records(db, users, "starter_list").ITEMS[0].data

        def rename(first_name: str) -> str:
            db.execute(update(WorkflowUser).where(WorkflowUser.id == anna).values(first_name=first_name))
            db.commit()
            return db.scalar(select(WorkflowUser.full_name).where(WorkflowUser.id == anna))

        born = rename("Anna")
        _start(db, users)
        service_projections.sync_projections(db)
        service_projections.sweep(db)
        assert shown() == {"started_by": str(anna), "name_then": born, "name_now": born}

        # The instance did not change, so its rows stay; only the view follows the profile.
        married = rename("Annabel")
        service_projections.sweep(db)
        assert shown() == {"started_by": str(anna), "name_then": born, "name_now": married}

        # Built anew from the same instance, the id is the same and the projected name another.
        assert repository_projection.request_rebuild(db, "starters")
        service_projections.sweep(db)
        assert shown() == {"started_by": str(anna), "name_then": married, "name_now": married}


def test_a_source_without_projections_names_none(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        register_data_source(name="plain", workflows=["TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))

        assert _records(db, users, source="plain").projections == []


def test_an_aggregate_tells_how_current_its_projections_are(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        register_data_source(name="plain", workflows=["TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))
        service_projections.sync_projections(db)
        service_projections.sweep(db)

        def counted(source="fact_list", **asked) -> tuple[list, list[tuple]]:
            stored = repository.load_user(db, users.user("anna").user.id)
            response = service_data_sources.aggregate(db=db, user=stored, source_name=source, params={}, measure="count", **asked)
            db.rollback()
            return [group.value for group in response.groups], [(projection.name, projection.status) for projection in response.projections]

        # A stored instance is not counted yet, and the count says that it may be behind.
        _start(db, users)
        assert counted() == ([0], [("facts", "updating")])
        assert counted(group_by="status") == ([], [("facts", "updating")])

        service_projections.sweep(db)
        assert counted() == ([1], [("facts", "up_to_date")])
        assert counted(group_by="status") == ([1], [("facts", "up_to_date")])
        assert counted("plain") == ([1], [])


def test_a_source_reads_only_the_projections_it_declares(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        def source(name, query, **declared):
            register_data_source(name=name, key="workflow_instance_id", fields=[], **declared)(query)
            return lambda: _records(db, users, source=name)

        undeclared = source("undeclared", lambda src, user: select(src.projection("facts").c.workflow_instance_id), workflows=["TestFlowBff"])
        with pytest.raises(DataSourceResourceError, match="does not declare the projection 'facts'"):
            undeclared()
        unasked = source("unasked", lambda src, user: select(src.projection_state("facts").c.workflow_instance_id), workflows=["TestFlowBff"])
        with pytest.raises(DataSourceResourceError, match="does not declare the projection 'facts'"):
            unasked()
        # The table itself is no way around the declaration.
        direct = source("direct", lambda src, user: select(SourceFact.__table__.c.workflow_instance_id), workflows=["TestFlowBff"])
        with pytest.raises(DataSourceResourceError, match="reads 'ext_projtest_source_fact', which the source does not declare"):
            direct()

        # A projection with several tables is asked which one.
        unnamed = source("unnamed", lambda src, user: select(src.projection("steps").c.workflow_instance_id), projections=["steps"])
        with pytest.raises(DataSourceResourceError, match="name one of the tables of the projection 'steps': SourceStep, TestBaseNote"):
            unnamed()
        named = source("named", lambda src, user: select(src.projection("steps", SourceStep).c.workflow_instance_id), projections=["steps"])
        assert named().COUNT == 0
