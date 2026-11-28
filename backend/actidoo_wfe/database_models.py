# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from sqlalchemy import Select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import ExecutableDDLElement
from sqlalchemy.sql.compiler import DDLCompiler

from actidoo_wfe.helpers.modules import import_submodules


# We need to import all models here, to make them known to alembic
def load_all_models():
    import_submodules("actidoo_wfe.wf.models")
    import_submodules("actidoo_wfe.async_scheduling")
    import_submodules("actidoo_wfe.session")
    import_submodules("actidoo_wfe.cache")


class CreateInvokerView(ExecutableDDLElement):
    """Create or replace a view with the privileges of the user reading it."""

    def __init__(self, name: str, query: Select):
        self.name = name
        self.query = query


@compiles(CreateInvokerView, "mysql", "mariadb", "postgresql")
def _compile_create_invoker_view(view: CreateInvokerView, compiler: DDLCompiler, **kw) -> str:
    name = compiler.preparer.quote(view.name)
    query = compiler.sql_compiler.process(view.query, literal_binds=True)
    if compiler.dialect.name == "postgresql":
        return f"CREATE OR REPLACE VIEW {name} WITH (security_invoker = true) AS {query}"
    return f"CREATE OR REPLACE SQL SECURITY INVOKER VIEW {name} AS {query}"


class DropViewIfExists(ExecutableDDLElement):
    def __init__(self, name: str):
        self.name = name


@compiles(DropViewIfExists)
def _compile_drop_view_if_exists(view: DropViewIfExists, compiler: DDLCompiler, **kw) -> str:
    return f"DROP VIEW IF EXISTS {compiler.preparer.quote(view.name)}"
