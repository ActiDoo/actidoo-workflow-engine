# Pages reference

This page is for extension developers. It lists how an extension registers a [page](../concepts/pages.md), which blocks it can call, how it declares an [area](../concepts/areas.md) of the menu, what the address of a page holds and which REST paths serve it. How pages and areas work is explained on the concept pages.

## Registration

The arguments of `register_page` from `actidoo_wfe.wf.extensions`. It decorates the page function.

| Argument | Type and default | Meaning |
|---|---|---|
| `name` | text, required | The name of the page and the last part of its address. It starts with a lowercase letter and holds lowercase letters, digits and underscores. |
| `roles` | list of text, required | The roles that may open the page. A user needs one of them. |
| `sources` | list of text, empty | The names of the [data sources](data-sources.md) the page uses. |
| `title` | text, none | The heading of the page. Without it the `name` is shown. |
| `catalog` | text, none | The id of the catalog that translates the title and the labels. |

## The page object

The page function receives one argument, the page. Its type is `Page` from `actidoo_wfe.wf.extensions`.

| Member | Meaning |
|---|---|
| `user` | The user who asks for the page. |
| `locale` | The locale of that user. |
| `select(key, label, options, default)` | A selection among `options`, given as values or pairs of value and label, that returns the value of the chosen option. |
| `text(key, label, default, max_length)` | An input for a line of text of at most `max_length` characters, 200 unless given, that returns the text that was entered. |
| `date(key, label, default)` | An input for a day that returns the chosen day as a date, or nothing. |
| `checkbox(key, label, default)` | An input that is on or off, off unless `default` is set, that returns whether it is on. |
| `tabs(key, options, default)` | A row of tabs, with `options` given as for `select`, that returns the value of the selected tab. |
| `heading(text)` | A heading above the blocks that follow. |
| `paragraph(text)` | A text for the reader, such as a hint or an explanation, shown as plain text with its line breaks. |
| `expander(label, expanded)` | A section the user opens and closes, closed at first unless `expanded` is set. |
| `columns(*widths)` | Blocks side by side: one column per argument, which gives its share of the width, returned from left to right. |
| `table(key, source, params, columns, selectable, selection_view, search, page_size, sort, title, export)` | A table widget that returns the [selected record](#selected-record), or nothing. |
| `key_figure(label, source, params, measure, field)` | A [key figure](../glossary.md#key-figure): one number over the records of the source. |
| `chart(source, group_by, bucket, kind, params, measure, field, title)` | A [chart](../glossary.md#chart) with one value per group of records of the source. |
| `timeline(items, title, empty)` | A timeline of `TimelineItem` entries, or the text `empty` while there are none. |
| `task_form(selection, task, title)` | The read-only form of the completed user task `task` of the workflow instance of the selected record, shown only if the source grants access to task data and delivers the instance to the user. |
| `submitted_forms(selection, title)` | The submitted forms of the workflow instance of the selected record, in task order, shown only if the source delivers that instance and grants access to its task data. |
| `current_record(selection, fields)` | The current fields, files and available actions of the selected record of a model-backed source. A record with earlier versions offers them as its history. |
| `start_workflow(workflow, label)` | A button that starts the workflow, shown only if the user may start it and labelled with the title of the workflow unless `label` is given. |

A key starts with a lowercase letter and holds lowercase letters, digits and underscores. A page uses each key once.

## Record overview

| Template from `actidoo_wfe.wf.extensions` | Meaning |
|---|---|
| `record_overview(page, source, key, columns)` | The [record overview](../glossary.md#record-overview) of a data source that delivers the records of a data model: a table widget with search and export under the key `key`, `records` unless given, with the fields named in `columns`. |

## Table widget

| Argument | Type and default | Meaning |
|---|---|---|
| `key` | text, required | The key of the block. |
| `source` | text, required | One of the sources declared by the page. |
| `params` | dictionary, empty | The parameters of the source. |
| `columns` | list of text, all | The fields to show, in this order. |
| `selectable` | boolean, false | Whether the user can select a record. |
| `selection_view` | `"inline"` or `"detail"`, `"inline"` | With `"inline"` the selected record stays a row of the table. With `"detail"` it replaces the table, with a link back to the list. |
| `search` | boolean, true | Whether the table has a search field. |
| `page_size` | number, 20 | The number of records per page, between 1 and 200. |
| `sort` | text, by key | The order while the user has not chosen one, as `<field>.asc` or `<field>.desc`. |
| `title` | text, label of the source | What stands above the table. An empty text leaves the title out. |
| `export` | boolean, false | Whether the user can download the records as CSV, see [export](../concepts/data-sources.md#export). |

A record of a data model has a link that opens it with its versions and files. With `selection_view="detail"` the link opens the detail view of the page instead.

## Selected record

What a selectable table widget returns while a record is selected. Its type is `Selection` from `actidoo_wfe.wf.extensions`.

| Member | Meaning |
|---|---|
| `key` | The key of the record, as text. |
| `instance_id` | The id of the workflow instance of the record, or nothing if the source names no instance key or the record has none. |
| `source` | The name of the source of the table. |
| `params` | The parameters the table gave the source. |

## Key figure and chart

Both show an [aggregate](../concepts/data-sources.md#aggregates) of a data source.

| Argument | Type and default | Meaning |
|---|---|---|
| `source` | text, required | One of the sources declared by the page. |
| `params` | dictionary, empty | The parameters of the source. |
| `measure` | text, `count` | `count` for the number of records, or `sum` or `avg` of `field`. |
| `field` | text, none | The declared field to sum or average. The number is displayed as that field is. |
| `label` | text, required | Key figure only: what the number says. |
| `title` | text, none | Chart only: the heading of the chart. |
| `group_by` | text, required | Chart only: the declared field whose values form the groups. |
| `bucket` | text, none | Chart only: `day`, `week`, `month` or `year`. The field in `group_by` then holds a time, and the groups are spans of time. |
| `kind` | text, `bar` | Chart only: `bar`, or `line` for a line through spans of time. A line needs a `bucket`. |

## Timeline item

| Field | Type and default | Meaning |
|---|---|---|
| `title` | text, required | What happened. |
| `subtitle` | text, none | A second line, for example the lane. |
| `person` | text, none | Who did it. |
| `on_behalf_of` | text, none | For whom `person` acted, if as a delegate. |
| `state` | text, none | `ready`, `completed`, `error` or `cancelled`. |
| `at` | date and time, none | When it began. |
| `until` | date and time, none | When it ended. |

## Components

| Component | Meaning |
|---|---|
| `course(page, selection, title, empty)` | The [course](../glossary.md#course) of the workflow instance of the selected record, as a timeline. The source of the selection has an instance key. |

## Areas

The arguments of `register_area` from `actidoo_wfe.wf.extensions`.

| Argument | Type and default | Meaning |
|---|---|---|
| `id` | text, required | The id of the area and a part of its address. It starts with a lowercase letter and holds lowercase letters, digits and underscores. |
| `label` | text, none | The name of the area. An extension that only adds entries leaves it out. |
| `catalog` | text, none | The id of the catalog that translates the label and the entry labels of this declaration. |
| `order` | number, none | Areas with a lower order come first. Areas without an order follow by name. |
| `entries` | list of entries, empty | What the area offers. |

The entries, also from `actidoo_wfe.wf.extensions`. Each takes an optional `label` that replaces the name of what it leads to.

| Entry | Meaning |
|---|---|
| `page_entry(name)` | Opens the registered page. |
| `workflow_start_entry(name)` | Starts the workflow and opens its first task. |

## Addresses

| Address | Meaning |
|---|---|
| `<frontend>/areas` | The areas as tiles. |
| `<frontend>/areas/<area>` | The area with its first entry. |
| `<frontend>/areas/<area>/pages/<page>` | A page inside its area. |
| `<frontend>/areas/<area>/pages/<page>/records/<source>/<key>` | A record of a data model with its versions, inside the area. |
| `<frontend>/areas/<area>/instances` | The area with no task chosen. |
| `<frontend>/areas/<area>/instances/<instance>` | The open tasks of a workflow instance for the user, inside the area. |
| `<frontend>/areas/<area>/instances/<instance>/<task>` | The form of a task, inside the area. |
| `<frontend>/pages/<page>` | A page without the side navigation of an area. |
| `<frontend>/pages/<page>/records/<source>/<key>` | Such a record, opened from a page without an area. |

The state of a page is in the query string.

| Name | Meaning |
|---|---|
| `<key>` of an input | The value of the input. |
| `<key>` of a table widget | The key of the selected record. |
| `<key>.offset` | The number of records the table skips. |
| `<key>.sort` | The order of the table. |
| `<key>.search` | The text the table searches for. |
| `<key>.f_<field>` | A column filter of the table. |

## REST paths

User paths of the workflow [BFF](../glossary.md#bff). Every path needs the role `wf-user`. All but the downloads need the client version of [ADR 011](../adr/adr_011_bff_contract_version.md). The paths below `{page}/sources/{source}` take the parameters of the source as `params`, a JSON object.

| Method and path | Meaning |
|---|---|
| `GET <API_PATH>/wfe/bff/user/areas` | The areas with the entries the user may use. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}` | The page as a list of blocks. The query string carries the values of inputs and selections. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/records` | A page of the records of a source that the page names. For the parameters see the [data sources reference](data-sources.md#request-for-records). |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/aggregate` | A count, sum or average over the records of a source that the page names. For the parameters see the [data sources reference](data-sources.md#request-for-an-aggregate). |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/export.csv` | The download of the records of a source as CSV. It takes the parameters of a request for records. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/records/{key}/versions` | The versions of a record of a data model, the oldest first, with the follow-up workflows the current one offers. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/records/{key}/versions/{version}/attachments/{hash}` | The download of a file that this version of the record holds. |
| `POST <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/actions/{action}` | Starts the follow-up workflow for the record identified by `{"key": "..."}` in the JSON body and returns the workflow instance id. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/instances/{instance}/tasks/{task}/form` | The read-only form of a completed user task. |
| `GET <API_PATH>/wfe/bff/user/pages/{page}/sources/{source}/instances/{instance}/tasks/{task}/attachments/{hash}` | The download of a file that this form shows. |
