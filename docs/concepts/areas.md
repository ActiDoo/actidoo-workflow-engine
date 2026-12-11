# Areas

This page is for extension developers and architects. It explains how extensions fill the menu, what a user finds in it and how a user works on their tasks inside an area. How a page works is on [Pages](pages.md). The other items of the menu are not covered.

## What an area is

An [area](../glossary.md#area) groups [entries](../glossary.md#entry) of the menu under an id. An entry opens a page or starts a workflow. Extensions declare the areas. All areas together are one item of the menu.

A user who opens that item sees the areas as tiles. Inside an area a side navigation lists its entries. With only one area the tiles are skipped.

![An area: its entries as a side navigation on the left, below them the tasks of the user, the page of the first entry on the right.](../img/area-navigation.png)

*The demo area of the engine. With `SHOW_TEST_WORKFLOWS` on, it holds the expense dashboard, the expense records page and the start of a new expense.*

## Declarations are merged

Any extension can add entries to an area by naming its id.

| Case | Behaviour |
|---|---|
| Two declarations name the same id. | The area has the entries of both. An entry that is named twice appears once. |
| Only one declaration gives a label or an order. | The area uses it. |
| Declarations give different labels or different orders. | The declaration of the module whose name sorts first applies. The engine logs a warning that names both modules. |
| A declaration names a page, a workflow or a catalog that does not exist. | The engine does not start and names the area and the module. |

## What a user finds

| Case | Behaviour |
|---|---|
| The user has none of the roles of a page. | The entry of the page is missing. |
| A records page has a menu entry and its model is empty. | Users with a page role can open the empty table. |
| The user may not start a workflow, or the workflow is not activated. | The entry of the workflow is missing. |
| An area has no entry for the user. | The area is missing. |
| There is no area for the user. | The item is missing from the menu. |
| An extension registers a data model or a data source. | The menu does not change. A page shows the records, and its entry in an area puts it into the menu. |

The menu only decides what is offered. Access is checked again where an entry leads: by the page, by its data sources and by the start of the workflow.

## Working inside an area

An area is about workflows: those it has a start entry for, and those that the data sources of its pages read. Below the navigation the user finds their tasks in these workflows: the [workflow instances](../glossary.md#workflow-instance) with an open task for them, as in the list of open tasks, with a search.

| Case | Behaviour |
|---|---|
| The user chooses an entry of the area that starts a workflow. | The area asks whether to start, because a start creates a workflow instance at once. Nothing happens if the user cancels. |
| The user confirms the start, or starts a workflow on a page of the area, with its start button or from a record. | The workflow instance is created. Its first task opens beside the navigation. The workflow instance appears in the list if the area is about its workflow. |
| The user starts a workflow with "Start workflow" in the header. | The first task opens in the list of open tasks, outside the area, as from anywhere else in the application. |
| The user picks a workflow instance from the list. | Its task opens beside the navigation. |
| The user submits a task. | The user stays in the area. No task is chosen, and the list no longer holds the workflow instance unless another of its tasks waits for the user. |
| The area is about no workflow. | It has no list. |

## Order and names

Areas with an order come first, sorted by it. The others follow by name.

An entry takes the title of its page or workflow. An entry can carry a label of its own.

Labels are message ids. A declaration names a [catalog](../glossary.md#catalog). The engine translates the label of the area, and each entry label, with the catalog of the declaration that gave it, and shows it in the language of the user. An entry that another extension adds with a label of its own is therefore translated with the catalog of that extension.

## Related

- [ADR 015](../adr/adr_015_overview_pages.md) — why the menu is filled by extensions
- [Pages](pages.md) — what a page entry opens
- [Pages reference](../reference/pages.md#areas) — how an area is declared
- [Build a page](../guides/extension-developers/build-a-page.md) — a page with its menu entry, step by step
