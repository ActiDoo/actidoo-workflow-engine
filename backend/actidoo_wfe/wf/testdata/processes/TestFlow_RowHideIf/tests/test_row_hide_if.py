# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from pathlib import Path

import pytest

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.wf.form_transformation import transform_camunda_form_from_file
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def test_rows_keep_their_hidden_fields_in_the_layout():
    form = transform_camunda_form_from_file(Path(__file__).parents[1] / "Form010_Fill.form")
    layout = form.uischema["ui:layout"]
    assert layout["Row_risk"] == ["Field_text_five", "Field_text_ten", "period"]
    assert layout["Row_fixed"] == ["field_a", "field_b"]
    assert form.uischema["field_a"]["ui:columns"] == 8
    assert form.uischema["field_a"]["ui:hideif"] == "=hide_a = true"


@pytest.mark.parametrize("period, hide_a", [("five", False), ("ten", True)])
def test_form_submits_with_either_field_of_a_row_hidden(db_engine_ctx, period, hide_a):
    with db_engine_ctx():
        workflow = WorkflowDummy(
            db_session=SessionLocal(),
            users_with_roles={"initiator": ["wf-user"]},
            workflow_name="TestFlow_RowHideIf",
            start_user="initiator",
        )
        workflow.user("initiator").submit(
            task_data={"period": period, "hide_a": hide_a, "field_a": "a", "field_b": "b"},
            workflow_instance_id=workflow.workflow_instance_id,
        )
        workflow.assert_completed()
