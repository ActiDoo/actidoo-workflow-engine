# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Registering a projection: what its tables must look like, and what a name stands for."""

import uuid

import pytest
import sqlalchemy.types as ty
from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.wf.exceptions import ProjectionNotFoundError
from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_projections import projection_registry, register_projection

TestBase = extension_model_base("projtest")


class Fact(TestBase, ProjectionMixin):
    _ext_table = "registry_fact"
    amount: Mapped[int | None] = mapped_column(ty.Integer, nullable=True)


class Step(TestBase, ProjectionMixin):
    _ext_table = "registry_step"


class OwnKey(TestBase):
    """Rows that are not told apart per workflow instance."""

    _ext_table = "registry_own_key"
    id: Mapped[int] = mapped_column(ty.Integer, primary_key=True)


class Kept(TestBase):
    """Rows that would stay behind when their workflow instance is deleted."""

    _ext_table = "registry_kept"
    workflow_instance_id: Mapped[uuid.UUID] = mapped_column(ty.Uuid, ForeignKey("workflow_instances.id"), primary_key=True)
    row_key: Mapped[str] = mapped_column(ty.String(190), primary_key=True)


@pytest.fixture(autouse=True)
def _own_registrations(isolated_projection_registry):
    pass


def _rows(state):
    return []


def test_a_projection_is_registered_with_its_workflow_revision_and_tables():
    register_projection(name="facts", workflow="TestFlowBff", revision=3, tables=[Fact, Step])(_rows)

    projection = projection_registry.get("facts")

    assert (projection.name, projection.workflow, projection.revision, projection.tables, projection.project) == ("facts", "TestFlowBff", 3, (Fact, Step), _rows)
    assert projection_registry.of_workflow("TestFlowBff") == [projection]
    assert projection_registry.of_workflow("TestFlow_SelectOne") == []
    with pytest.raises(ProjectionNotFoundError, match="'missing' is not registered"):
        projection_registry.get("missing")


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"name": "Facts"}, "must start with a lowercase letter"),
        ({"revision": 0}, "whole number from 1"),
        ({"revision": "1"}, "whole number from 1"),
        ({"tables": []}, "must name the tables it writes"),
        ({"tables": [dict]}, "is no mapped table"),
        ({"tables": [OwnKey]}, "must be \\(workflow_instance_id, row_key\\)"),
        ({"tables": [Kept]}, "ON DELETE CASCADE"),
    ],
)
def test_an_invalid_declaration_fails_at_registration(declaration, message):
    with pytest.raises(ValueError, match=message):
        register_projection(**{"name": "facts", "workflow": "TestFlowBff", "revision": 1, "tables": [Fact], **declaration})(_rows)


def test_a_name_and_a_table_belong_to_one_projection():
    register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[Fact])(_rows)
    # Importing the module again registers the same function again.
    register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[Fact])(_rows)

    with pytest.raises(ValueError, match="already registered with another function"):
        register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[Fact])(lambda state: [])
    with pytest.raises(ValueError, match="Fact already belongs to the projection 'facts'"):
        register_projection(name="other_facts", workflow="TestFlowBff", revision=1, tables=[Step, Fact])(_rows)


def test_what_a_projection_names_is_checked_once_every_workflow_is_known():
    register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[Fact])(_rows)
    register_projection(name="steps", workflow="Gone", revision=1, tables=[Step])(_rows)

    assert projection_registry.validate(workflow_exists=lambda name: name == "TestFlowBff") == ["Projection 'steps' names the unknown workflow 'Gone'."]
