# Workflow views

This page is for extension developers who write data sources, and for architects. It explains what the two workflow views contain. Their columns are listed in the [reference](../reference/workflow-views.md). The internal workflow tables are not covered.

## What they are

The engine offers two database views over its workflow tables. One has a row per workflow instance. The other has a row per user task that an instance reached. Both are [workflow views](../glossary.md#workflow-view).

The internal tables may change with any release. The views keep the name and the meaning of their columns; a release may add columns.

A view copies nothing. It shows the committed state of the tables at the time of the query.

A [data source](data-sources.md) reads the views through what it declares. It gets the rows of its declared workflows and no others.

## Workflow instances

| Case | Behaviour |
|---|---|
| The instance is running. | The status is `running`. The end time is empty. |
| The instance completed. | The status is `completed`. The end time is the time of completion. |
| The instance was cancelled. | The status is `cancelled`. The end time, the user who cancelled and the reason are set. |
| The instance was cancelled before release 0.1.47. | The status is `completed`. The user who cancelled and the reason are empty. The view shows `cancelled` only if the engine recorded who cancelled the instance, which it does since 0.1.47. |
| A task of the instance is in error state. | The error flag is set. The status does not change. |
| The instance is stored again, for whatever reason. | The revision counts up. |

## User tasks

| Case | Behaviour |
|---|---|
| The instance has not reached a user task yet; the engine only predicts it. | The task has no row. |
| The user task is ready. | The status is `ready`. The ready time is set. |
| The user task became ready before the engine recorded that time, and is ready, completed or in error. | The task has a row. The ready time is empty. |
| The user task was cancelled before the engine recorded ready times. | The task has no row. The view takes a cancelled task as reached only if it has a ready time. |
| The user task was completed. | The status is `completed`. The completion time and the user who completed it are set. |
| The user task ended in error. | The status is `error`. |
| The user task was open when the instance was cancelled. | The status is `cancelled`. |
| A task is repeated, for example once per list entry. | Every repetition has a row of its own. |

Titles of instances and tasks are stored as the workflow wrote them. The views do not translate them.

To compare a time with a day, for example the day a user chose on a page, declare the parameter as a time (`datetime`). The day then stands for the moment it begins in the time zone of the deployment (`TIME_ZONE`).

## Related

- [ADR 015](../adr/adr_015_overview_pages.md) — why the views exist
- [Data sources](data-sources.md) — how the views are read
- [Projections](projections.md) — for what the views do not hold
- [Workflow views reference](../reference/workflow-views.md) — the columns
