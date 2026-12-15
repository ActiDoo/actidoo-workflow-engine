# Projections

This page is for extension developers, operators and architects. It explains what a projection is, when its rows follow a change of a workflow instance and what happens when that fails. How to write one is in the guide [Define a projection](../guides/extension-developers/define-a-projection.md). How to watch them is in [Monitor projections](../guides/operators/monitor-projections.md). Why projections work this way is in [ADR 015](../adr/adr_015_overview_pages.md).

## What a projection is

A [projection](../glossary.md#projection) derives rows from the stored state of a workflow instance. An extension registers a function for one workflow. The function receives the state of one instance and returns the rows that describe it. The engine writes them into tables that belong to the extension.

A projection holds what the [workflow views](workflow-views.md) do not: values from the data of the workflow and its tasks, and values computed from them, such as how long an approval took. A [data source](data-sources.md) reads the tables like any other table it declares.

The rows are derived data. They can be built anew from the stored workflow instances at any time. A [data model](../glossary.md#data-model) is different: a workflow writes its records, and they have a history of their own.

## How the rows follow a change

1. The engine stores a workflow instance. In the same transaction it records an [update request](../glossary.md#update-request) for each projection of that workflow: the instance is to be projected. If the transaction is rolled back, the update request is gone with it.
2. In the background the engine works through the update requests. It goes round the projections and takes a portion of each.
3. For each instance it reads the stored state and calls the function of the projection. No transaction is open while the function runs.
4. It publishes the result in a transaction of its own: it replaces the rows of that instance and records which state they describe.
5. It publishes only if the instance and the definition of the projection are still what the rows were derived from. Otherwise it discards the rows, and the update request stays for the next round.

A change shows in the workflow views at once and in a projection a little later, usually within a minute.

## Cases

| Case | Behaviour |
|---|---|
| An instance changes several times before the background work gets to it. | It is projected once, in its latest state. |
| An instance changes while its rows are being derived. | The result is discarded. The instance is projected again in its new state. |
| An instance is being stored at the moment its rows are to be published. | The engine does not wait. It comes back to the instance in a later round. |
| Reading the stored instance or deriving its rows fails. | Previously published rows stay available. The engine tries again after one minute and after ten minutes. |
| Three attempts for an instance fail. | The engine stops trying. The instance is listed as failed until an operator has it tried again or the instance changes. |
| An attempt fails after the instance or the projection definition has changed. | The old attempt appears in the history. The update request keeps its retry count and due time. |
| A returned row omits a field with a default. | The field takes its default, including when it previously held another value. An explicit null is stored if the column permits it. |
| The function returns a row of a table the projection does not name, a row without a key, or two rows with the same key. | The attempt counts as failed. |
| The function returns an empty list. | The instance has no rows. Previously published rows are removed. |
| The function returns something else than rows, for example nothing because a `return` is missing. | The attempt counts as failed. |
| A workflow instance is deleted. | Its rows and its update requests are deleted with it. |
| The workflow has no projection. | Storing an instance records no update request. |

## Rebuilds

A projection carries a revision. The developer raises it whenever the function derives something else than before.

A projection name belongs to one workflow. Registering that name for another workflow stops startup. Use a new projection name and tables for the other workflow.

| Case | Behaviour |
|---|---|
| A projection is registered for the first time. | The engine builds its rows for every existing instance of the workflow. |
| The application starts with a higher revision than the database knows. | The engine builds the rows of every instance anew. |
| The application starts with the same revision. | Nothing is rebuilt. |
| The application starts with a lower revision than the database knows. | Nothing changes. This process leaves the projection to the processes that know the current definition. |
| An operator requests a rebuild. | The engine builds the rows of every instance anew. A request during a rebuild merges with it. |

A rebuild goes through the instances in portions and remembers how far it got, so it continues after a restart. It asks for no further instances while many updates of the projection are due. An update that waits for a later attempt after a failure does not count. Changes that happen during a rebuild are projected alongside it.

While a rebuild runs, the tables hold rows of both revisions: an instance keeps its old rows until it is built anew.

## What readers see

A reader of the tables sees, for each workflow instance, the rows that were published last. An instance that was never projected has no rows.

| State of a projection | Meaning |
|---|---|
| Rebuilding | The rows are being built for every instance. |
| Updating | The rows of some instances are behind: an update is waiting or has failed. |
| Up to date | Every instance is shown as it was stored last. |

A data source that reads a projection passes this state on with its records. A table widget shows a note while the projection is not up to date. A source can also read, per workflow instance, how far the projection is.

A query that combines a workflow view with a projection may show two moments in time: the view is current, the projection may be behind. A rule that decides who may see something should therefore rest on the workflow views or on data models, not on the rows of a projection.

## Limits

The function is given the stored state and nothing else. It gets no database session.

One process of a deployment works on projections at a time.

During a rolling update, processes of the old version store instances without an update request for a projection they do not know. Instances that change in that time may stay behind until they change again. A rebuild after the update brings them up to date.

## Related

- [ADR 015](../adr/adr_015_overview_pages.md) — why projections are asynchronous
- [Data sources](data-sources.md) — how the tables of a projection are read
- [Workflow views](workflow-views.md) — what can be read without a projection
- [Projections reference](../reference/projections.md) — registration, the state a function receives, commands and paths
- [Define a projection](../guides/extension-developers/define-a-projection.md) — step by step
- [Monitor projections](../guides/operators/monitor-projections.md) — for operators
