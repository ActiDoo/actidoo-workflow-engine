# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""How the values of records are shown, filtered and exported.

What a field does not declare follows from the type of its column: how a value
is displayed and which filter a table offers for it.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import uuid
from decimal import Decimal
from typing import Any

import sqlalchemy as sa

from actidoo_wfe.database import FlexibleUuid, JSONBlob, UTCDateTime, ZlibJSONBlob
from actidoo_wfe.helpers.bff_table import (
    BooleanFilterField,
    DatetimeSearchFilterField,
    FilterField,
    IntegerSearchFilterField,
    TextSearchFilterField,
    UUidSearchFilterField,
)
from actidoo_wfe.wf.types_data_source import DisplayType

log = logging.getLogger(__name__)


def display_type(col_type) -> DisplayType:
    """Map a SQLAlchemy column type to a frontend display type.

    Order matters: the JSON blobs report ``python_type == str`` and must be
    caught before the generic ``python_type`` fallback. ``file`` is never
    inferred — it must be declared explicitly via ``FieldDef(type="file")``.
    """
    if isinstance(col_type, (JSONBlob, ZlibJSONBlob)):
        return "string"
    if isinstance(col_type, FlexibleUuid):
        return "string"
    if isinstance(col_type, (UTCDateTime, sa.DateTime, sa.TIMESTAMP)):
        return "datetime"
    if isinstance(col_type, sa.Date):
        return "date"
    if isinstance(col_type, sa.Boolean):
        return "boolean"
    if isinstance(col_type, sa.Float):
        return "number"
    if isinstance(col_type, sa.Numeric):
        return "decimal"
    if isinstance(col_type, sa.Integer):
        return "number"
    try:
        python_type = col_type.python_type
    except NotImplementedError:
        return "string"
    if python_type is uuid.UUID:
        return "string"
    if python_type is bool:
        return "boolean"
    if python_type is Decimal:
        return "decimal"
    if python_type in (int, float):
        return "number"
    if python_type is dt.datetime:
        return "datetime"
    if python_type is dt.date:
        return "date"
    if python_type is str:
        return "string"
    log.warning("No display-type mapping for column type %r; defaulting to 'string'", col_type)
    return "string"


def serialize_value(value: Any, display: DisplayType | None = None) -> Any:
    """Convert a value to a JSON-safe representation for the given display type."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def filter_field_for(name: str, col, override_type: DisplayType | None) -> FilterField | None:
    """Pick a BFFTable filter field from the SQLAlchemy column type.

    Derived from the column type (not the display type), since uuid collapses to
    ``string`` there. ``decimal``/float/json columns get no filter for now.
    """
    if override_type == "file":
        return None
    col_type = col.type
    if isinstance(col_type, FlexibleUuid):
        return UUidSearchFilterField(name=name)
    if isinstance(col_type, (UTCDateTime, sa.DateTime, sa.TIMESTAMP, sa.Date)):
        return DatetimeSearchFilterField(name=name)
    if isinstance(col_type, sa.Boolean):
        return BooleanFilterField(name=name)
    if isinstance(col_type, sa.Integer):
        return IntegerSearchFilterField(name=name)
    if isinstance(col_type, sa.String):
        return TextSearchFilterField(name=name)
    try:
        python_type = col_type.python_type
    except NotImplementedError:
        python_type = None
    if python_type is uuid.UUID:
        return UUidSearchFilterField(name=name)
    if python_type is str:
        return TextSearchFilterField(name=name)
    if python_type is bool:
        return BooleanFilterField(name=name)
    if python_type is int:
        return IntegerSearchFilterField(name=name)
    return None


def _neutralize_formula(text: str) -> str:
    """Defang CSV/formula injection: a cell that a spreadsheet would evaluate as a
    formula (leading ``=``, ``+``, ``-``, ``@`` after optional whitespace) is
    prefixed with an apostrophe so Excel/Sheets treat it as literal text.

    Applied to every exported cell, so it is model-agnostic — exported values come
    from workflow forms and are attacker-controllable.
    """
    if text and text.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _csv_cell(value: Any) -> str:
    """Flatten a serialized value to a single, formula-safe CSV cell."""
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):  # file refs
                parts.append(str(item.get("filename") or item.get("hash") or ""))
            else:
                parts.append(str(item))
        return _neutralize_formula(", ".join(parts))
    if isinstance(value, dict):
        return _neutralize_formula(json.dumps(value, ensure_ascii=False))
    return _neutralize_formula(str(value))


def csv_text(header: list[str], rows: list[list[Any]]) -> str:
    """A CSV of serialized values under a header line, every cell safe against formulas."""
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])
    return output.getvalue()
