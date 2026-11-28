# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, aliased, mapped_column

from actidoo_wfe.wf.exceptions import DataSourceResourceError
from actidoo_wfe.wf.service_data_sources import check_resources

metadata = sa.MetaData()
view = sa.Table("workflow_view_instances", metadata, sa.Column("id", sa.Integer, primary_key=True), sa.Column("workflow_name", sa.String(20)))
users = sa.Table("workflow_users", metadata, sa.Column("id", sa.Integer, primary_key=True), sa.Column("email", sa.String(20)))
expenses = sa.Table(
    "ext_demo_expense",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("workflow_instance_id", sa.Integer),
    sa.Column("amount", sa.Integer),
)


class Base(DeclarativeBase):
    pass


class Expense(Base):
    __tablename__ = "ext_demo_expense"
    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_instance_id: Mapped[int]
    amount: Mapped[int]


class User(Base):
    __tablename__ = "workflow_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str]


# What the resources of a source hand out: the view, limited to the declared workflows.
limited = sa.select(view).where(view.c.workflow_name.in_(["Declared"]))
instances = limited.subquery("workflow_instances")


def _check(statement) -> None:
    check_resources(statement, source_name="probe", tables=frozenset({"ext_demo_expense"}), trusted=(limited,))


@pytest.mark.parametrize(
    "statement",
    [
        sa.select(instances.c.id),
        sa.select(instances.c.id, expenses.c.amount).join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id, isouter=True),
        sa.select(instances.alias("i").c.id),
        sa.select(aliased(instances).c.id),
        sa.select(Expense.amount, instances.c.id).join_from(instances, Expense, Expense.workflow_instance_id == instances.c.id),
        sa.select(Expense),
        sa.union_all(sa.select(instances.c.id), sa.select(expenses.c.id)),
        sa.select(sa.select(instances.c.id).cte("c").c.id),
        sa.select(instances.c.workflow_name, sa.func.count()).group_by(instances.c.workflow_name),
        sa.select(instances.c.id, sa.select(sa.func.max(expenses.c.amount)).where(expenses.c.workflow_instance_id == instances.c.id).scalar_subquery()),
        sa.select(instances.c.id).where(sa.exists().where(expenses.c.workflow_instance_id == instances.c.id)),
        sa.select(instances.c.id, sa.literal(1).label("one")),
        sa.select(sa.case((instances.c.workflow_name == "Declared", "x"), else_="y"), sa.func.coalesce(instances.c.id, 0)),
    ],
    ids=[
        "view",
        "join with a declared table",
        "alias of the view",
        "orm alias of the view",
        "orm column of a declared table",
        "orm entity of a declared table",
        "union",
        "cte",
        "count",
        "scalar subquery",
        "exists",
        "literal value",
        "case and function",
    ],
)
def test_a_query_over_the_declared_resources_passes(statement):
    _check(statement)


@pytest.mark.parametrize(
    "statement",
    [
        sa.select(view.c.id),
        sa.select(instances.c.id).where(instances.c.id == view.c.id),
        sa.select(users.c.email),
        sa.select(instances.c.id).where(instances.c.id == users.c.id),
        sa.select(instances.c.id).join_from(instances, users, users.c.id == instances.c.id),
        sa.select(instances.c.id, sa.select(users.c.email).limit(1).scalar_subquery()),
        sa.select(instances.c.id).where(sa.exists().where(users.c.id == instances.c.id)),
        sa.select(instances.c.id).order_by(users.c.email),
        sa.select(instances.c.workflow_name).group_by(instances.c.workflow_name).having(sa.select(sa.func.count()).select_from(users).scalar_subquery() > 0),
        sa.select(sa.select(users.c.id).cte("c").c.id),
        sa.union_all(sa.select(instances.c.id), sa.select(users.c.id)),
        sa.select(instances.c.id, sa.select(users.c.email).where(users.c.id == instances.c.id).lateral("l").c.email),
        sa.select(sa.table("workflow_users", sa.column("email")).c.email),
        sa.select(User.email),
        sa.select(User),
        sa.select(aliased(User).email),
    ],
    ids=[
        "view without the limit",
        "view without the limit in a condition",
        "from",
        "condition",
        "join",
        "scalar subquery",
        "exists",
        "order by",
        "having",
        "cte",
        "union",
        "lateral",
        "table named by hand",
        "orm column",
        "orm entity",
        "orm alias",
    ],
)
def test_a_table_the_source_does_not_declare_is_rejected(statement):
    with pytest.raises(DataSourceResourceError, match="does not declare"):
        _check(statement)


@pytest.mark.parametrize(
    "statement",
    [
        sa.select(instances.c.id).where(sa.text("1 = 1")),
        sa.select(instances.c.id, sa.text("(SELECT email FROM workflow_users LIMIT 1)")),
        sa.select(instances.c.id, sa.literal_column("(SELECT 1)")),
        sa.text("SELECT 1"),
        sa.text("SELECT id FROM workflow_users").columns(sa.column("id")),
        sa.select(sa.text("SELECT id FROM workflow_users").columns(sa.column("id")).subquery().c.id),
    ],
    ids=["condition", "column", "literal column", "statement", "statement with columns", "subquery"],
)
def test_sql_written_as_text_is_rejected(statement):
    with pytest.raises(DataSourceResourceError, match="SQL written as text"):
        _check(statement)
