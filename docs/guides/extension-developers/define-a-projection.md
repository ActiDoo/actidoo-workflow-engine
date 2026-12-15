# Define a projection

This guide is for extension developers. It shows how to derive a table from the stored state of a workflow, read it in a data source and test it. What a projection is and how it behaves is explained in [Projections](../../concepts/projections.md). The page that shows the data is covered in [Build a page](build-a-page.md).

The example continues the expense approval of the other pages. The `acme` project has a workflow `ExpenseApproval`. Its page is to show how long each approval took. Neither the workflow views nor the `Expense` records hold that number.

## 1. Define the table

A projection writes into a table of your project. Use the base class your project already has for its tables.

```python
from decimal import Decimal

from sqlalchemy import Numeric
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.wf.models import ProjectionMixin, extension_model_base

AcmeModel = extension_model_base("acme")


class ExpenseFact(AcmeModel, ProjectionMixin):
    _ext_table = "expense_fact"  # the table ext_acme_expense_fact

    approval_hours: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
```

The mixin gives the table its key: the workflow instance and a `row_key` that tells the rows of one instance apart. The rows of an instance are deleted with it.

Add a revision for the table to the migration chain of your project, as for a data model. See [Migrations](../../data-models.md#migrations).

## 2. Register the function

```python
from actidoo_wfe.wf.extensions import WorkflowInstanceState, register_projection


@register_projection(name="acme_expense_facts", workflow="ExpenseApproval", revision=1, tables=[ExpenseFact])
def expense_facts(state: WorkflowInstanceState) -> list[ExpenseFact]:
    approval = next((task for task in state.tasks if task.task_name == "ApproveExpense" and task.status == "completed"), None)
    if approval is None or approval.ready_at is None or approval.completed_at is None:
        return [ExpenseFact(row_key="expense")]
    hours = (approval.completed_at - approval.ready_at).total_seconds() / 3600
    return [ExpenseFact(row_key="expense", approval_hours=round(hours, 2))]
```

The function gets the stored state of one workflow instance: what the workflow views show of it, its data and the tasks it reached. It returns the rows for that instance. It reads nothing else, so the same state always gives the same rows.

The names of users are the exception. They come from the user profiles when the update runs, so a row keeps the name of that moment. Project the id of a user instead and read the name in the data source: the workflow views give the current one. If the function uses a setting, such as the time zone in which it cuts a date, raise `revision` when that setting changes.

For an instance without rows the function returns an empty list. A function that returns nothing fails the update, so a forgotten `return` shows up as an error. A generator function may simply end without a row.

An instance may lack what the function looks for. Here an expense that waits for its approval gets a row with an empty value, and so does an approval from before the engine recorded when a task became ready.

Put the function into a module of your project that the [Venusian scan](../../glossary.md#venusian-scan) reaches, and restart the backend. The engine builds the rows for the instances that exist. From then on it brings them up to date in the background after every change of an instance.

## 3. Read the table in a data source

A data source declares the projection and gets its table from the resources.

```python
from sqlalchemy import Select, select

from actidoo_wfe.wf.extensions import FieldDef, Resources, UserRepresentation, register_data_source


@register_data_source(
    name="acme_approvals",
    workflows=["ExpenseApproval"],
    projections=["acme_expense_facts"],
    key="id",
    instance_key="id",
    fields=[
        FieldDef("title", label="Title"),
        FieldDef("status", label="Status"),
        FieldDef("approval_hours", label="Approval (hours)"),
    ],
)
def acme_approvals(src: Resources, user: UserRepresentation) -> Select:
    instances, facts = src.workflow_instances, src.projection("acme_expense_facts")
    return select(instances.c.id, instances.c.title, instances.c.status, facts.c.approval_hours).join(
        facts, facts.c.workflow_instance_id == instances.c.id, isouter=True
    )
```

The outer join keeps an instance in the list while its row is not there yet. A table widget over this source shows a note while the projection is behind.

A page can now show the average: `page.key_figure(label="Average approval in hours", source="acme_approvals", measure="avg", field="approval_hours")`.

Who gets a record still has to follow from the workflow views or from data models. The rows of a projection may be a moment behind.

## 4. Change the projection

When the function derives something else than before, raise `revision`. At the next start the engine builds the rows of every instance anew. Until an instance is built anew, readers see its old rows. A new column needs a migration as well.

Before you deploy a changed function, try it against the instances of a database: `python -m actidoo_wfe.cli projections check acme_expense_facts` runs it for every instance and writes nothing. It lists the instances for which the function fails.

To remove a projection, delete its registration and drop its tables in a migration. The engine keeps what it knows about a projection in its own tables `data_projections` and `data_projection_states`, and does not remove it when the registration disappears. In the same migration, delete the rows of the projection from both: by `name` in `data_projections`, by `projection` in `data_projection_states`.

## 5. Test the projection

In a test, `update_projections` does at once what the engine does in the background.

```python
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.testing.projections import update_projections
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def test_an_expense_that_waits_for_its_approval_has_no_duration(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        WorkflowDummy(
            db_session=db,
            users_with_roles={"clerk": ["wf-user"]},
            workflow_name="ExpenseApproval",
            start_user="clerk",
        )

        assert update_projections(db) == {"published": 1}

        assert db.scalars(select(ExpenseFact.approval_hours)).all() == [None]
```

`update_projections` returns how the updates ended, for example `{"published": 1}` or `{"failed": 1}`. A test that registers a projection of its own takes the fixture `isolated_projection_registry`.

## Related

- [Projections](../../concepts/projections.md) — what happens when, and what happens on failure
- [Projections reference](../../reference/projections.md) — every argument, the state a function receives, the commands
- [Build a page](build-a-page.md) — a data source and a page, step by step
- [Monitor projections](../operators/monitor-projections.md) — for operators
