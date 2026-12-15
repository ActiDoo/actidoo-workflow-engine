# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The projection commands of the developer CLI."""

import json
import uuid

import pytest
import typer
from sqlalchemy import update
from typer.testing import CliRunner

from actidoo_wfe.cli import app
from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import cli_projections, repository_projection, service_application, service_projections
from actidoo_wfe.wf.models import DataProjectionState, ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")


class CliFact(TestBase, ProjectionMixin):
    _ext_table = "cli_fact"


# Set by a test to make the projection fail, or to have it return something else than rows.
_broken: list = []
_returned: list = []


@pytest.fixture(autouse=True)
def _projection(isolated_projection_registry):
    @register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[CliFact])
    def facts(state):
        if _broken:
            raise RuntimeError("no fact today")
        return _returned[0] if _returned else [CliFact(row_key="instance")]

    yield
    _broken.clear()
    _returned.clear()


def _instances(db, count: int) -> list[uuid.UUID]:
    CliFact.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"]})
    started = [service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id) for _ in range(count)]
    db.commit()
    service_projections.sync_projections(db)
    return started


def _give_up(db) -> None:
    _broken.append(True)
    for _ in range(3):
        service_projections.sweep(db)
        db.execute(update(DataProjectionState).where(DataProjectionState.status == "pending").values(next_attempt_at=repository_projection._now()))
        db.commit()
    _broken.clear()


def test_the_group_holds_the_projection_commands():
    result = CliRunner().invoke(app, ["projections", "--help"])

    assert result.exit_code == 0
    for command in ("status", "failures", "retry", "rebuild", "check"):
        assert f" {command} " in result.output


# The commands are called directly: run through the group, they would connect and scan first.
def test_the_status_shows_every_projection_also_for_monitoring(db_engine_ctx, capsys):
    with db_engine_ctx():
        db = SessionLocal()
        _instances(db, 2)

        cli_projections.status()
        assert capsys.readouterr().out.startswith("facts (TestFlowBff, revision 1): rebuilding, rebuilt 0 of 2; 2 pending, oldest since ")

        service_projections.sweep(db)
        cli_projections.status(as_json=True)
        (facts,) = json.loads(capsys.readouterr().out)
        assert (facts["name"], facts["status"], facts["pending"], facts["failed"], facts["rebuilt"]) == ("facts", "up_to_date", 0, 0, 2)


def test_failures_are_listed_and_retried(db_engine_ctx, capsys):
    with db_engine_ctx():
        db = SessionLocal()
        first, second = _instances(db, 2)
        _give_up(db)

        cli_projections.failures("facts")
        listed = capsys.readouterr().out
        assert listed.count("3 attempts") == 2 and str(first) in listed and "RuntimeError: no fact today" in listed

        cli_projections.retry("facts", instance=second)
        cli_projections.retry("facts")
        cli_projections.retry("facts")
        assert capsys.readouterr().out.splitlines() == ["1 update(s) will be tried again", "1 update(s) will be tried again", "0 update(s) will be tried again"]
        assert service_projections.sweep(db) == {"published": 2}


def test_a_rebuild_is_requested_unless_one_is_under_way(db_engine_ctx, capsys):
    with db_engine_ctx():
        db = SessionLocal()
        _instances(db, 1)

        cli_projections.rebuild("facts")
        service_projections.sweep(db)
        cli_projections.rebuild("facts")

        assert capsys.readouterr().out.splitlines() == ["A rebuild is under way already", "Rebuild requested"]


def test_a_check_runs_the_projection_for_every_instance_and_writes_nothing(db_engine_ctx, capsys):
    with db_engine_ctx():
        db = SessionLocal()
        first, second = sorted(_instances(db, 2))

        cli_projections.check("facts")
        assert capsys.readouterr().out == "2 workflow instance(s) checked, 0 failed\n"

        _broken.append(True)
        with pytest.raises(typer.Exit) as stopped:
            cli_projections.check("facts")
        assert stopped.value.exit_code == 1
        assert capsys.readouterr().out.splitlines() == [f"{first}  RuntimeError: no fact today", f"{second}  RuntimeError: no fact today", "2 workflow instance(s) checked, 2 failed"]

        # Neither rows nor attempts came of it.
        with SessionMaker() as session:
            assert session.query(CliFact).count() == 0
            assert {state.attempts for state in session.query(DataProjectionState)} == {0}


@pytest.mark.parametrize("returned", [None, False, 0])
def test_a_check_fails_for_a_projection_that_returns_no_rows(db_engine_ctx, capsys, returned):
    with db_engine_ctx():
        db = SessionLocal()
        (instance_id,) = _instances(db, 1)
        _returned.append(returned)

        with pytest.raises(typer.Exit) as stopped:
            cli_projections.check("facts")

        assert stopped.value.exit_code == 1
        assert capsys.readouterr().out.splitlines() == [f"{instance_id}  TypeError: The projection returned {returned} instead of rows. Return [] for no rows.", "1 workflow instance(s) checked, 1 failed"]
        with SessionMaker() as session:
            assert session.query(CliFact).count() == 0
            assert {state.attempts for state in session.query(DataProjectionState)} == {0}


def test_an_unknown_projection_is_refused(db_engine_ctx):
    with db_engine_ctx():
        for command in (cli_projections.failures, cli_projections.retry, cli_projections.rebuild, cli_projections.check):
            with pytest.raises(typer.BadParameter, match="'missing' is not registered"):
                command("missing")
