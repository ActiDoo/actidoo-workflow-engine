# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Build BFF tables for workflow queries."""

import datetime
import uuid
from collections.abc import Mapping
from functools import lru_cache

from sqlalchemy import Select, select
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from actidoo_wfe.helpers.bff_table import (
    BFFTable,
    BffTableQuerySchemaBase,
    BooleanFilterField,
    CursorBFFTable,
    DatetimeSearchFilterField,
    FilterField,
    IntegerSearchFilterField,
    RowBFFTable,
    TextSearchFilterField,
    UUidSearchFilterField,
    get_bff_table_query_schema,
    get_db_field,
    parse_bff_table_query_params,
)
from actidoo_wfe.helpers.schema import CursorPaginatedData, PaginatedData
from actidoo_wfe.wf import views
from actidoo_wfe.wf.exceptions import DataSourceParameterError
from actidoo_wfe.wf.service_data_sources import SourceRecords, filter_type
from actidoo_wfe.wf.types import RecordsResponse

_FILTERS = {
    uuid.UUID: UUidSearchFilterField, datetime.date: DatetimeSearchFilterField,
    bool: BooleanFilterField, int: IntegerSearchFilterField, str: TextSearchFilterField,
}


class CodeFilterField(TextSearchFilterField):
    """A text field with declared values: its filter takes one of them whole. The search still finds parts."""

    def add_database_query_parameters(self, query: Select, request_params: BffTableQuerySchemaBase, field_to_dbfield_map: dict) -> Select:
        value = getattr(request_params, "f_" + self.name, None)
        if value is None:
            return query
        return query.where(get_db_field(field_name=self.name, query=query, field_to_dbfield_map=field_to_dbfield_map) == value)


def offset_page(params: BffTableQuerySchemaBase) -> views.ReadPage:
    """Bind the browser's filters and paging to the query a workflow view authorizes."""
    def read(db: Session, query: Select, *, order_by, fields=None) -> PaginatedData:
        table = BFFTable(db=db, request_params=params, query=query, field_to_dbfield_map=fields or {}, default_order_by=order_by)
        return table.get_paginated_data()

    return read


def cursor_page(params: BffTableQuerySchemaBase) -> views.ReadCursorPage:
    def read(db: Session, query: Select, *, cursor_sort, cursor_id) -> CursorPaginatedData:
        table = CursorBFFTable(db=db, request_params=params, query=query, field_to_dbfield_map={}, cursor_sort=cursor_sort, cursor_id=cursor_id)
        return table.get_paginated_data()

    return read


@lru_cache(maxsize=256)
def _table_query_schema(source_name: str, sortable: tuple[str, ...], filters: tuple[tuple[str, type[FilterField]], ...]) -> type[BffTableQuerySchemaBase]:
    """The table-query schema for one set of delivered fields; built once per set."""
    return get_bff_table_query_schema(
        schema_name=f"DataSource{source_name}Query",
        sorting_fields=list(sortable),
        filter_fields=[filter_type(name=name) for name, filter_type in filters],
        add_global_search_filter=True,
    )


def source_table(db: Session, records: SourceRecords, query: Mapping[str, str]) -> RowBFFTable:
    filters = tuple(
        (field.name, CodeFilterField if kind is str and field.values else _FILTERS[kind])
        for field, column in records.columns
        if (kind := filter_type(column, field.type)) is not None
    )
    schema = _table_query_schema(records.source.name, tuple(field.name for field, _ in records.columns), filters)
    unknown = [name for name in query if name.startswith("f_") and name not in schema.__fields__]
    if unknown:
        raise DataSourceParameterError(records.source.name, [{"loc": (name,), "msg": "The source has no such filter.", "type": "value_error"} for name in unknown])
    return RowBFFTable(
        db=db,
        request_params=parse_bff_table_query_params(schema, QueryParams(query)),
        query=select(records.relation),
        field_to_dbfield_map={},
        default_order_by=records.relation.c[records.source.key].asc(),
    )


def record_page(db: Session, records: SourceRecords, query: Mapping[str, str]) -> RecordsResponse:
    page = source_table(db, records, query).get_paginated_data()
    return records.page(db, page.items, page.count)
