# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""How the values of records are shown and exported."""

import pytest
from sqlalchemy import Boolean, DateTime, Integer, Numeric, String

from actidoo_wfe.database import FlexibleUuid
from actidoo_wfe.wf.service_data_sources import csv_text, display_type


@pytest.mark.parametrize(
    ("column_type", "shown_as"),
    [
        (FlexibleUuid(), "string"),
        (String(50), "string"),
        (Integer(), "number"),
        (Numeric(10, 2), "decimal"),
        (Boolean(), "boolean"),
        (DateTime(), "datetime"),
    ],
)
def test_a_field_is_shown_as_its_column_type_says(column_type, shown_as):
    assert display_type(column_type) == shown_as


@pytest.mark.parametrize("formula", ["=1+2", "\t=cmd", "+1+2", "-2+3", "@SUM(A1)"])
def test_an_exported_cell_is_no_formula(formula):
    """A spreadsheet would evaluate such a cell, also behind leading whitespace. The apostrophe makes it text."""
    assert csv_text(["Name"], [[formula]]).splitlines()[1] == "'" + formula
