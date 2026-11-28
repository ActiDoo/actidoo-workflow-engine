# Build a page

This guide is for extension developers. It shows how to add a page to a workflow project: a data source, the page that shows its records, its entry in the menu and a test. What pages, data sources and areas are is explained in [Pages](../../concepts/pages.md), [Data sources](../../concepts/data-sources.md) and [Areas](../../concepts/areas.md).

The example continues the expense approval of the other pages. The `acme` project has a workflow `ExpenseApproval` and a data model `Expense`. The page lists the expenses with their state and shows the course of the selected one.

![A page inside its area: a status selection and a date input, two tabs, a table of expense claims with a follow-up workflow per record, the course of the selected claim and a button that starts a new one.](../../img/page-expense-claims.png)

*The demo page of the engine, built the same way. With `SHOW_TEST_WORKFLOWS` on, it is in the menu under Areas.*

## 1. Register the data source

A data source is a function that returns a query for one user. Put it into a module of your project that the [Venusian scan](../../glossary.md#venusian-scan) reaches.

```python
from sqlalchemy import Select, select

from actidoo_wfe.wf.service_data_sources import FieldDef, Resources, register_data_source
from actidoo_wfe.wf.types import UserRepresentation


@register_data_source(
    name="acme_expenses",
    workflows=["ExpenseApproval"],
    data_models=["Expense"],
    key="id",
    instance_key="id",
    fields=[
        FieldDef("title", label="Title"),
        FieldDef("amount", label="Amount", format="currency:EUR"),
        FieldDef("status", label="Status", values={"running": "Running", "completed": "Completed", "cancelled": "Cancelled"}),
        FieldDef("created_at", label="Started"),
        FieldDef("created_by_name", label="Started by"),
    ],
)
def acme_expenses(src: Resources, user: UserRepresentation, *, status: str | None = None) -> Select:
    instances, expenses = src.workflow_instances, src.model("Expense")
    query = select(
        instances.c.id,
        expenses.c.title,
        expenses.c.amount,
        instances.c.status,
        instances.c.created_at,
        instances.c.created_by_name,
    ).join_from(instances, expenses, expenses.c.workflow_instance_id == instances.c.id, isouter=True)
    # Approvers see every expense. Everyone else sees their own.
    if "expense-approver" not in user.roles:
        query = query.where(instances.c.created_by_id == user.id)
    if status is not None:
        query = query.where(instances.c.status == status)
    return query
```

The source declares what it reads: the workflow `ExpenseApproval` and the data model `Expense`. `src` offers exactly that. `src.workflow_instances` holds the instances of the declared workflows, `src.model("Expense")` the table of the data model. A query that reads anything else is refused.

The query decides what each user gets. Here an approver gets every expense, everyone else only the expenses they started. Write such a condition for every source: without it, every user of the page gets every record.

`status` is a parameter. A page can pass it. Parameters are keyword-only arguments and need a type. They come from the browser, so use them to narrow what is shown, never to decide what a user may see.

`key` names the column that identifies a record. `instance_key` names the column with the id of the workflow instance, which the course needs. In this source both are the id of the instance.

Add `task_data=True` if the users of the source should also read what was entered: the course then opens the form of every completed user task, with its files. Leave it out and the forms stay closed.

A record can offer follow-up workflows. Declare them as `actions`:

```python
from sqlalchemy import column

from actidoo_wfe.wf.service_data_sources import ActionDef, requires_role

actions=[
    ActionDef(
        key="correct",
        label="Correct",
        target="ExpenseCorrection",
        # Approvers correct an expense, and only one that is completed.
        row_filter=lambda query, db, user: requires_role("expense-approver")(query, db, user).where(column("status") == "completed"),
        payload=lambda record: {"source_id": str(record.id), "title": record.title},
    ),
]
```

The table shows the button on the records that pass the filter. A click asks for confirmation, starts the workflow with the data from `payload` and opens its first task.

## 2. Register the page

```python
from actidoo_wfe.wf.service_pages import Page, course, register_page


@register_page(
    name="acme_expenses",
    title="Expenses",
    roles=["expense-approver", "expense-viewer"],
    sources=["acme_expenses"],
)
def acme_expenses_page(page: Page) -> None:
    status = page.select(
        "status",
        label="Status",
        options=[("", "All"), ("running", "Running"), ("completed", "Completed")],
    )
    params = {"status": status or None}
    selected = page.table(
        "expenses",
        source="acme_expenses",
        params=params,
        columns=["title", "amount", "status", "created_at", "created_by_name"],
        selectable=True,
        sort="created_at.desc",
    )
    course(page, source="acme_expenses", params=params, instance=selected, title="Course")
```

The function runs every time the page is asked for. Its argument is typed as `Page`, so an editor offers the blocks and their arguments. `page.select` returns the chosen status, and the table gets it as a parameter of its source. `page.table` returns the key of the selected record. `course` shows the course of that workflow instance, and nothing while no record is selected.

To start a workflow without a record, add a button: `page.start_workflow("ExpenseApproval", label="Enter an expense")`. Only users who may start the workflow see it.

A page can also show numbers over the same records. A key figure is one number, a chart one value per group. Both take the source and its parameters, as the table does.

```python
    page.key_figure(label="Expenses", source="acme_expenses", params=params)
    page.key_figure(label="Total amount", source="acme_expenses", params=params, measure="sum", field="amount")
    by_status, per_month = page.columns()
    with by_status:
        page.chart(title="Amount per status", source="acme_expenses", params=params, group_by="status", measure="sum", field="amount")
    with per_month:
        page.chart(title="Expenses per month", source="acme_expenses", params=params, group_by="created_at", bucket="month", kind="line")
```

Key figures that follow one another share a row, and `page.columns()` puts blocks side by side; `page.columns(2, 1)` makes the first column twice as wide as the second. The rules are listed under [Layout](../../concepts/pages.md#layout). For a page with several views, `page.tabs` returns the selected tab like a selection; call only the blocks of that tab. The [pages reference](../../reference/pages.md#the-page-object) lists every block.

A user needs one of the `roles` to open the page. The page can only use the `sources` it names.

Restart the backend. The page is at `<frontend>/pages/acme_expenses`.

## 3. Put the page into the menu

An area groups what belongs together in the menu. Declare one and list the page in it.

```python
from actidoo_wfe.wf.service_pages import page_entry, register_area, workflow_start_entry

register_area(
    "acme_expenses",
    label="Expenses",
    entries=[
        page_entry("acme_expenses"),
        page_entry("expenses"),
        workflow_start_entry("ExpenseApproval", label="Enter an expense"),
    ],
)
```

The menu gets the item Areas. Inside the area the navigation lists the dashboard, the page with the [records of the `Expense` model](../../data-models.md#show-the-records-on-a-page) and the start of a new expense. A user sees an entry only if they may use what it leads to.

Another module of the project, or another extension, adds to the same area by declaring it again with the same id and its own entries.

## 4. Translate the texts

Titles and labels are message ids. To translate them, register a catalog under an id and name it in the source and in the page.

```python
from pathlib import Path

from actidoo_wfe.i18n import register_catalog

register_catalog("acme_pages", Path(__file__).parent / "i18n")
```

The folder holds one file per locale: `i18n/locales/de/LC_MESSAGES/acme_pages.po`. Then pass `catalog="acme_pages"` to `register_data_source`, `register_page` and `register_area`. Texts without a translation appear as written.

Two commands maintain the files. `python -m actidoo_wfe.cli i18n extract-catalog acme_pages` writes the template `acme_pages.pot` with the labels of the source and the texts of the page. `python -m actidoo_wfe.cli i18n update-catalog acme_pages de` creates or updates the German file and keeps what is translated. The extraction finds the texts of a page in its function: write them out as `label=`, `title=`, `empty=` or as options. A text that the function computes is not found.

The values in a record are data and are not translated. For a field that holds a code, declare the labels of its values with `values=`, as the status above does. They are message ids like the label of the field, and tables and charts show them in place of the code.

## 5. Test the page

The pytest plugin of the engine renders a page the way a request does. The example starts an expense and checks what an approver and another user get.

```python
from actidoo_wfe.database import SessionLocal
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def test_an_approver_sees_the_expenses_of_others(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = WorkflowDummy(
            db_session=db,
            users_with_roles={
                "clerk": ["wf-user", "expense-viewer"],
                "approver": ["wf-user", "expense-approver"],
                "colleague": ["wf-user", "expense-viewer"],
            },
            workflow_name="ExpenseApproval",
            start_user="clerk",
        )

        page = render_page(db, "acme_expenses", wf.user("approver").user.id, status="running")
        assert page.block("status").value == "running"
        assert [record.key for record in page.records("expenses").ITEMS] == [str(wf.workflow_instance_id)]

        page = render_page(db, "acme_expenses", wf.user("colleague").user.id)
        assert page.records("expenses").COUNT == 0
```

`render_page` takes the name of the page, the id of the user and the values from the address. `page.block(key)` gives a block, `page.records(key)` the records its table shows. `page.of_type("key_figure")` gives the key figures, and `page.aggregate(block)` the numbers that a key figure or a chart shows. A page that the user may not open raises `PageNotFoundError`.

## Related

- [Pages](../../concepts/pages.md) and [Data sources](../../concepts/data-sources.md) — the concepts
- [Pages reference](../../reference/pages.md) and [Data sources reference](../../reference/data-sources.md) — every argument
- [Workflow views reference](../../reference/workflow-views.md) — the columns a source can read
- [Workflows](../../workflows.md) — testing a workflow with the pytest plugin
