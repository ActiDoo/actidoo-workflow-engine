# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Counts, sums and averages over the records of a data source, grouped or not."""

import datetime

import pytest
from sqlalchemy import func, select, update

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.settings import settings
from actidoo_wfe.venusian_scan import scan_modules
from actidoo_wfe.wf import repository, service_application, service_data_sources
from actidoo_wfe.wf.exceptions import DataSourceParameterError
from actidoo_wfe.wf.models import WorkflowInstance
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.testdata.datamodels import demo_expense_model
from actidoo_wfe.wf.tests.helpers.demo_trip import trip
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from actidoo_wfe.wf.types import AggregateResponse


@pytest.fixture(autouse=True)
def _claims(isolated_data_model_registry, isolated_data_source_registry, isolated_catalogs):
    """The expense claims a user entered, each with the expense it recorded."""
    scan_modules(demo_expense_model)

    @register_data_source(
        name="claims",
        workflows=["TestFlowDemoExpenseCreate"],
        data_models=["DemoTravelExpenseClaim", "DemoTravelExpenseClaimItem"],
        key="id",
        fields=[
            FieldDef("title"),
            FieldDef("amount", format="currency:EUR"),
            FieldDef("category", values={"Food": "Meals"}),
            FieldDef("created_at"),
            # Declared as what the column does not hold.
            FieldDef("status", type="number"),
            FieldDef("workflow_name", type="date"),
            # An expression without a type of its own.
            FieldDef("age_days", type="number"),
        ],
    )
    def claims(src, user, *, category: str | None = None, since: datetime.datetime | None = None):
        instances, expenses = src.workflow_instances, src.model("DemoTravelExpenseClaim")
        items = src.model("DemoTravelExpenseClaimItem")
        query = select(instances.c.id, expenses.c.title, items.c.amount, items.c.category, instances.c.created_at, instances.c.status, instances.c.workflow_name)
        query = query.add_columns(func.datediff(instances.c.created_at, instances.c.created_at).label("age_days"))
        query = query.join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id).join_from(expenses, items).where(instances.c.created_by_id == user.id)
        if since is not None:
            query = query.where(instances.c.created_at >= since)
        return query if category is None else query.where(items.c.category == category)


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "demo-editor"], "ben": ["wf-user", "demo-editor"], "admin": ["wf-admin"]})


def _claim(db, users: WorkflowDummy, user: str, title: str, amount: float, category: str, started: datetime.date | None = None) -> None:
    instance_id = service_application.start_workflow(db=db, name="TestFlowDemoExpenseCreate", user_id=users.user(user).user.id)
    db.commit()
    users.user(user).submit(task_data=trip(title, amount, category), workflow_instance_id=instance_id)
    if started is not None:
        noon = datetime.datetime.combine(started, datetime.time(12), tzinfo=datetime.timezone.utc)
        db.execute(update(WorkflowInstance).where(WorkflowInstance.id == instance_id).values(created_at=noon))
        db.commit()


def _aggregate(db, users: WorkflowDummy, user: str, params=None, **asked) -> AggregateResponse:
    stored = repository.load_user(db, users.user(user).user.id)
    return service_data_sources.aggregate(db=db, user=stored, source_name="claims", params=params or {}, **asked)


def _groups(response: AggregateResponse) -> list[tuple]:
    return [(group.group, group.value) for group in response.groups]


def test_an_aggregate_counts_sums_and_averages_the_records(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 42.5, "Food")
        _claim(db, users, "anna", "Train", 100, "Travel")
        _claim(db, users, "anna", "Taxi", 20, "Travel")

        count = _aggregate(db, users, "anna", measure="count")
        assert (_groups(count), count.value_type, count.value_format) == ([(None, 3)], "number", None)

        # A sum or an average is shown as the field it measures.
        total = _aggregate(db, users, "anna", measure="sum", field="amount")
        assert (_groups(total), total.value_type, total.value_format) == ([(None, 162.5)], "decimal", "currency:EUR")
        average = _aggregate(db, users, "anna", measure="avg", field="amount")
        assert (_groups(average), average.value_format) == ([(None, pytest.approx(162.5 / 3, abs=0.0001))], "currency:EUR")

        # The parameters of the source narrow what is measured.
        assert _groups(_aggregate(db, users, "anna", params={"category": "Travel"}, measure="sum", field="amount")) == [(None, 120)]
        # Nothing to add up is nothing; the average of nothing is unknown.
        assert _groups(_aggregate(db, users, "anna", params={"category": "Hotel"}, measure="sum", field="amount")) == [(None, 0)]
        assert _groups(_aggregate(db, users, "anna", params={"category": "Hotel"}, measure="avg", field="amount")) == [(None, None)]
        # An expression to which the query gives no type is taken as the field declares it.
        assert _groups(_aggregate(db, users, "anna", measure="sum", field="age_days")) == [(None, 0)]


def test_equivalent_datetime_offsets_select_the_same_records(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 20, "Food")
        db.execute(update(WorkflowInstance).values(created_at=datetime.datetime(2026, 10, 31, 23, 30, tzinfo=datetime.timezone.utc)))
        for since in ("2026-10-31T23:00:00Z", "2026-11-01T00:00:00+01:00"):
            assert _groups(_aggregate(db, users, "anna", params={"since": since}, measure="count")) == [(None, 1)]


@pytest.mark.parametrize("bucket, last", [("day", "9999-12-31"), ("week", "9999-W52"), ("month", "9999-12"), ("year", "9999")])
def test_time_buckets_stop_at_the_display_limit_and_date_boundaries(bucket, last):
    assert service_data_sources._without_gaps(bucket, {last: 1}, 0) == [(last, 1)]
    first = service_data_sources._bucket_name(bucket, datetime.date(2000, 1, 3))
    buckets = service_data_sources._without_gaps(bucket, {first: 1, last: 2}, 0)
    assert len(buckets) == service_data_sources._MAX_GROUPS + 1
    assert buckets[-1] == (last, 2) and all(value == 0 for _, value in buckets[:-1])


def test_an_aggregate_covers_what_the_source_delivers_to_the_user(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 42.5, "Food")
        _claim(db, users, "anna", "Train", 100, "Travel")
        _claim(db, users, "ben", "Hotel", 300, "Travel")

        assert _groups(_aggregate(db, users, "anna", measure="sum", field="amount")) == [(None, 142.5)]
        assert _groups(_aggregate(db, users, "ben", measure="sum", field="amount")) == [(None, 300)]
        assert _groups(_aggregate(db, users, "ben", measure="count", group_by="category")) == [("Travel", 1)]


def test_groups_of_a_field_come_with_the_highest_value_first(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 42.5, "Food")
        _claim(db, users, "anna", "Train", 100, "Travel")
        _claim(db, users, "anna", "Taxi", 20, "Travel")
        _claim(db, users, "anna", "Pens", 42.5, "Office")

        amounts = _aggregate(db, users, "anna", measure="sum", field="amount", group_by="category")
        # Groups with the same value follow by name.
        assert _groups(amounts) == [("Travel", 120), ("Food", 42.5), ("Office", 42.5)]
        assert (amounts.group_type, amounts.more) == ("string", False)
        # The groups are the stored values; what the field calls them comes along.
        assert amounts.group_values == {"Food": "Meals"}
        assert _aggregate(db, users, "anna", measure="count", group_by="title").group_values is None
        assert _groups(_aggregate(db, users, "anna", measure="count", group_by="category"))[0] == ("Travel", 2)


def test_a_time_is_grouped_by_day_week_month_or_year_without_gaps(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Train", 100, "Travel", started=datetime.date(2026, 3, 2))
        _claim(db, users, "anna", "Hotel", 300, "Travel", started=datetime.date(2025, 12, 22))
        _claim(db, users, "anna", "Lunch", 42.5, "Food", started=datetime.date(2026, 1, 5))
        _claim(db, users, "anna", "Taxi", 20, "Travel", started=datetime.date(2026, 1, 7))

        def per(bucket, **asked):
            return _groups(_aggregate(db, users, "anna", group_by="created_at", bucket=bucket, **{"measure": "count", **asked}))

        # In order of time, with every bucket between the first and the last.
        assert per("year") == [("2025", 1), ("2026", 3)]
        assert per("month") == [("2025-12", 1), ("2026-01", 2), ("2026-02", 0), ("2026-03", 1)]
        # A week starts on Monday and belongs to the year that holds its Thursday.
        weeks = per("week")
        assert weeks[:4] == [("2025-W52", 1), ("2026-W01", 0), ("2026-W02", 2), ("2026-W03", 0)]
        assert (weeks[-1], len(weeks)) == (("2026-W10", 1), 11)
        days = per("day")
        assert (days[0], days[1], days[-1], len(days)) == (("2025-12-22", 1), ("2025-12-23", 0), ("2026-03-02", 1), 71)

        # No records add up to nothing; their average is unknown.
        assert per("month", measure="sum", field="amount") == [("2025-12", 300), ("2026-01", 62.5), ("2026-02", 0), ("2026-03", 100)]
        assert per("month", measure="avg", field="amount") == [("2025-12", 300), ("2026-01", 31.25), ("2026-02", None), ("2026-03", 100)]
        # A bucket is shown as a time, whatever the field is.
        assert _aggregate(db, users, "anna", measure="count", group_by="created_at", bucket="month").group_type is None


def test_days_are_counted_in_the_time_zone_of_the_deployment(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 42.5, "Food")
        # Half past midnight on 1 November in Berlin.
        db.execute(update(WorkflowInstance).values(created_at=datetime.datetime(2026, 10, 31, 23, 30, tzinfo=datetime.timezone.utc)))
        db.commit()

        @register_data_source(name="claims_since", workflows=["TestFlowDemoExpenseCreate"], key="id", fields=[FieldDef("created_at")])
        def claims_since(src, user, *, since: datetime.datetime):
            view = src.workflow_instances
            return select(view.c.id, view.c.created_at).where(view.c.created_at >= since)

        def counted() -> tuple:
            per_day = _groups(_aggregate(db, users, "anna", measure="count", group_by="created_at", bucket="day"))
            since = service_data_sources.aggregate(db=db, user=repository.load_user(db, users.user("anna").user.id), source_name="claims_since", params={"since": "2026-11-01"}, measure="count")
            return per_day, _groups(since)

        assert counted() == ([("2026-10-31", 1)], [(None, 0)])
        monkeypatch.setattr(settings, "time_zone", "Europe/Berlin")
        assert counted() == ([("2026-11-01", 1)], [(None, 1)])


def test_a_record_without_a_value_forms_a_group_but_belongs_to_no_bucket(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="instances", workflows=["TestFlowBff"], key="id", fields=[FieldDef("cancel_reason"), FieldDef("ended_at")])
        def instances(src, user):
            view = src.workflow_instances
            return select(view.c.id, view.c.cancel_reason, view.c.ended_at)

        for _ in range(2):
            running = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=running, reason="Mistake")
        db.commit()

        def count(**asked):
            stored = repository.load_user(db, users.user("anna").user.id)
            return _groups(service_data_sources.aggregate(db=db, user=stored, source_name="instances", params={}, measure="count", **asked))

        assert count(group_by="cancel_reason") == [(None, 1), ("Mistake", 1)]
        assert [value for _, value in count(group_by="ended_at", bucket="year")] == [1]


def test_an_aggregate_carries_a_limited_number_of_groups(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _claim(db, users, "anna", "Lunch", 42.5, "Food", started=datetime.date(2026, 1, 15))
        _claim(db, users, "anna", "Train", 100, "Travel", started=datetime.date(2026, 3, 15))
        _claim(db, users, "anna", "Pens", 10, "Office", started=datetime.date(2026, 3, 20))
        monkeypatch.setattr(service_data_sources, "_MAX_GROUPS", 2)

        # The groups with the highest values stay, and the most recent buckets.
        amounts = _aggregate(db, users, "anna", measure="sum", field="amount", group_by="category")
        assert (_groups(amounts), amounts.more) == ([("Travel", 100), ("Food", 42.5)], True)
        months = _aggregate(db, users, "anna", measure="count", group_by="created_at", bucket="month")
        assert (_groups(months), months.more) == ([("2026-02", 0), ("2026-03", 2)], True)
        years = _aggregate(db, users, "anna", measure="count", group_by="created_at", bucket="year")
        assert (_groups(years), years.more) == ([("2026", 3)], False)


@pytest.mark.parametrize(
    ("asked", "refused"),
    [
        ({"measure": "median", "field": "amount"}, "measure"),
        ({"measure": "sum"}, "field"),
        ({"measure": "count", "field": "amount"}, "field"),
        ({"measure": "avg", "field": "title"}, "field"),
        # A text does not add up, whatever the field is declared to show.
        ({"measure": "sum", "field": "status"}, "field"),
        ({"measure": "count", "group_by": "workflow_name", "bucket": "month"}, "bucket"),
        # The query delivers the id, but the source declares no field for it.
        ({"measure": "sum", "field": "id"}, "field"),
        ({"measure": "count", "group_by": "id"}, "group_by"),
        ({"measure": "count", "bucket": "month"}, "bucket"),
        ({"measure": "count", "group_by": "created_at", "bucket": "hour"}, "bucket"),
        ({"measure": "count", "group_by": "category", "bucket": "month"}, "bucket"),
    ],
)
def test_an_aggregate_that_does_not_fit_the_source_is_refused(db_engine_ctx, asked, refused):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        with pytest.raises(DataSourceParameterError) as error:
            _aggregate(db, users, "anna", **asked)

        assert error.value.errors[0]["loc"] == (refused,)
