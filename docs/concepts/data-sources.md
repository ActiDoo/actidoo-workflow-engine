# Data sources

This page is for extension developers and architects. It explains what a data source is, what it may read and how it decides which records a user gets. How a page shows the records is on [Pages](pages.md).

## What a data source is

A [data source](../glossary.md#data-source) delivers [records](../glossary.md#record) to a user. It is the only place that decides what a user reads. A [data model](../glossary.md#data-model), a workflow view and a projection store data; none of them has access rules of its own.

Data sources can serve other consumers independently of pages. A page can request records from each source it names.

## What a data source declares

An extension writes a function that receives the requesting user and parameters and returns a database query. The query determines which records and fields the user gets. Registering a data source creates no HTTP endpoint.

| Declaration | Meaning |
|---|---|
| Workflows | The source may read the [workflow views](workflow-views.md), limited to the instances and user tasks of these workflows. It can ask for the instances a user takes part in. |
| Data models | The source may read the tables of these [data models](../glossary.md#data-model). |
| Model | The data model whose records the source delivers, see [below](#the-records-of-a-data-model). |
| Projections | The source may read the tables of these [projections](projections.md), and how far each is for a workflow instance. |
| Key | The result column that identifies a record. |
| Instance key | The result column that holds the id of the record's workflow instance. A page needs it to show the course of a record. |
| Task data | Whether a user who gets a record may also read the completed forms of its workflow instance, with their files. Off unless declared. |
| Actions | The follow-up workflows that a record can start, each with a filter that says which records offer it. |
| Fields | How the result columns are labelled and displayed. |
| Parameters | The keyword arguments of the function. A consumer may pass them, for example a status. |

## How a request runs

1. The engine checks the parameters against the types the function declares.
2. The engine calls the function with the user and the parameters.
3. The engine checks that the query reads only what the source declares.
4. The database runs the query, with the filters, the search, the order and the page that the consumer asked for.
5. The answer holds the records of that page, their total number and the description of their fields.

## Cases

| Case | Behaviour |
|---|---|
| A parameter has the wrong type, or the function does not know it. | The request is refused and names the parameter. |
| The query reads a table that the source does not declare. | The request fails. Nothing is delivered. |
| The query reads a workflow view without the limit to the declared workflows. | The request fails. |
| The query contains SQL written as text. | The request fails. |
| A declared field is missing in the result of the query. | The field is left out of the description and of the records. |
| The result has a column without a declared field. | The column is not delivered. |
| A request sorts or filters by a field that is not declared. | The request is refused. |
| A source names a workflow, a data model, a projection or a catalog that does not exist. | The engine does not start and names the source. |
| The source declares projections. | The answer tells for each of them whether it is being rebuilt, is behind for some workflow instances, or is up to date. |

## The records of a data model

A source can say that its records are the records of one data model. Its key is then the id of the record, and its function delivers one row for each record: the current version. A page can open such a record with what the model keeps of it.

| Case | Behaviour |
|---|---|
| A page shows a record of the source. | The record opens with its versions, the oldest first. The current version offers the follow-up workflows of the record. |
| A version is shown. | Its field values come from the source query with that version as the current row of this record. Other records keep their current state. |
| The source query filters out an older version. | The entry keeps its version number, date, action and declared files. Its query fields are empty. |
| The source declares a file field. | A record carries the files of its current version, and each version its own. A file is downloaded through the page. |
| A user asks for the versions or a file of a record that the source does not deliver to them now. | The answer is "not found". |
| A user asks for a file of a field that the source does not declare. | The answer is "not found". |
| The source names a data model that is not workflow-managed. | The engine does not start and names the source. |

Who gets the current version of a record gets its older versions too.

## Export

A consumer can ask for the records of a source as CSV. The export follows the parameters, the search, the filters and the order of the request, but holds every record that matches, not one page. It holds every declared field under its label, in the language of the user. A cell that a spreadsheet would read as a formula is written as text.

## Follow-up workflows

A source can declare [record actions](../glossary.md#record-action). Every record tells which of them it offers to the user.

| Case | Behaviour |
|---|---|
| An action has no filter. | Every record offers it. |
| An action has a filter. | The records that pass the filter offer it. The filter may depend on the user and on fields of the record. |
| A start names a record that the source does not deliver to the user. | The answer is "not found". Nothing is started. |
| A start names an action that the record does not offer. | The answer is "not found". Nothing is started. |
| Several records of the source share one key. | None of them offers a follow-up workflow. A start that names the key fails, and nothing is started. |
| The user may not start the target workflow, or the workflow is not activated. | No record offers the action. A start is refused. |
| An action names a workflow that does not exist. | The engine does not start and names the source. |

A filter names a field of the record with `sqlalchemy.column("<field>")`.

The browser only names the record and the action. The data the workflow starts with is built on the server, from the record. An action can say how (`payload`); without that the workflow starts with `source_id`, the key of the record.

## Aggregates

A consumer can ask a source for an [aggregate](../glossary.md#aggregate) instead of records: the count of the records, or the sum or the average of a field that holds numbers. The aggregate runs over the same query as a request for records, so it covers the records that the user gets and no others. Nothing is stored. The database computes the aggregate when it is asked for.

| Case | Behaviour |
|---|---|
| No group is asked for. | The answer is one value over all records. |
| The aggregate is grouped by a field. | The answer has one value per value of that field, the highest first. Records without a value form a group of their own. |
| The aggregate is grouped by a [time bucket](../glossary.md#time-bucket). | The answer has one value per day, week, month or year, in order of time, from the first to the last bucket with records. Records without a time are left out. |
| A bucket between the first and the last has no records. | Its count and its sum are zero. Its average is empty. |
| There are more than 100 groups. | The answer holds the 100 groups with the highest values, or the 100 most recent buckets, and says that there are more. |
| A sum has no records to add up. | The sum is zero. |
| An average has no records. | The average is empty. |
| The aggregate names a field that is not declared, measures a field that holds no numbers, or asks for a time bucket of a field that holds no time. | The request is refused and names what does not fit. |
| A field is declared to be shown as a number or a date, but its column holds text. | The request is refused as well. The declared type says how a value is shown, not what the column holds. |

A time bucket is cut in the time zone of the deployment (`TIME_ZONE`, by default UTC), the same for every user. A field that holds a day without a time is taken as it is. A week starts on Monday and belongs to the year that holds its Thursday.

## What the check covers

The check on declared resources keeps the declarations true: a source cannot read a table without saying so. It does not judge the query. The developer stays responsible for the conditions that restrict the rows, and a query that forgets one delivers records to users who should not see them.

Parameters are no such condition. They come from the browser, and a user can send other values than the page gave its table. What a user may see has to follow from the user inside the query.

## Texts and languages

The label of a source and the labels of its fields are message ids. The source names a [catalog](../glossary.md#catalog), and the engine shows each label in the language of the user. Without a catalog the labels appear as written.

A field can give labels to the values it holds, for example to the codes of a status. Tables and charts show the label; a value without one appears as stored. Sorting, filtering and search use the stored value. The filter of such a field finds the records that hold exactly the value asked for; the search also finds a part of a value.

## Related

- [ADR 015](../adr/adr_015_overview_pages.md) — why data sources exist
- [Data models](../data-models.md) — the tables whose records a source can deliver
- [Workflow views](workflow-views.md) — what a source can read about workflow instances
- [Projections](projections.md) — tables derived from workflow instances that a source can read
- [Pages](pages.md) — how pages show records
- [Data sources reference](../reference/data-sources.md) — registration, resources, requests for records and aggregates
- [Build a page](../guides/extension-developers/build-a-page.md) — a data source and a page, step by step
