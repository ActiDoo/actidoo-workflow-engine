# Data sources reference

This page is for extension developers. It lists how an extension registers a [data source](../concepts/data-sources.md), what its function receives and what a request for records may ask. How a data source works is explained on the concept page.

## Registration

The arguments of `register_data_source` from `actidoo_wfe.wf.registry_data_source`. It decorates the function of the source.

| Argument | Type and default | Meaning |
|---|---|---|
| `name` | text, required | The name of the source. It starts with a letter and holds letters, digits and underscores. |
| `key` | text, required unless `model` is given | The result column that identifies a record. With `model` it is the id of the record, `id` unless given. |
| `fields` | list of `FieldDef`, required | The result columns that are delivered, with their labels and display. |
| `model` | text, none | The workflow-managed data model whose [records the source delivers](../concepts/data-sources.md#the-records-of-a-data-model). It counts as declared in `data_models`. |
| `workflows` | list of text, empty | The workflows whose instances and user tasks the source reads. |
| `data_models` | list of text, empty | The data models whose tables the source reads. |
| `projections` | list of text, empty | The [projections](projections.md) whose tables the source reads. |
| `instance_key` | text, none | The result column that holds the id of the record's workflow instance. Needs `workflows`. |
| `task_data` | boolean, false | Whether a user who gets a record may read the completed forms of its workflow instance. Needs `instance_key`. |
| `actions` | list of `ActionDef`, empty | The follow-up workflows that a record can start. |
| `label` | text, none | The name of the source for users. Without it the `name` is shown. |
| `catalog` | text, none | The id of the catalog that translates `label`, the field labels and the labels of values. |

A source declares at least one workflow, data model or projection.

## Fields

The arguments of `FieldDef` from `actidoo_wfe.wf.registry_data_source`.

| Argument | Type and default | Meaning |
|---|---|---|
| `name` | text, required | The result column. For the type `file`, the file field of the data model. |
| `label` | text, none | The column heading. Without it the `name` is shown. |
| `type` | text, inferred | How the value is displayed: `string`, `number`, `decimal`, `boolean`, `datetime` or `date`. Inferred from the column when not given. `file` shows the files of a record and needs `model`. |
| `format` | text, none | A display hint, for example `currency:EUR`. |
| `values` | dictionary, none | The labels of the values the field can hold, by value as text, for example `{"running": "Running"}`. Tables and charts show the label; a value without one appears as stored. Sorting, filtering and search use the stored value. |

## Actions

The arguments of `ActionDef` from `actidoo_wfe.wf.registry_data_source`. `requires_role(...)` from the same package is a filter that keeps every record for a user with one of the roles and none otherwise.

| Argument | Type and default | Meaning |
|---|---|---|
| `key` | text, required | The name of the action within the source. |
| `label` | text, required | The text of the button. |
| `target` | text, required | The workflow to start. |
| `row_filter` | function, none | Receives a query over the keys of records, the session and the user, and returns the query narrowed to the records that offer the action. A field of the record is named with `sqlalchemy.column("<field>")`. Without it every record offers the action. |
| `payload` | function, none | Receives the record and returns the data the workflow starts with. Without it the workflow starts with `source_id`, the key of the record. |

## The function

The function receives the resources and the user, then its parameters as keyword-only arguments with a type each. It returns the query. The user carries role names in `roles` and claim values by name in `claims`. The resource argument has type `Resources` from `actidoo_wfe.wf.registry_data_source`. The user has type `UserRepresentation` from `actidoo_wfe.wf.types`.

| Resource | Meaning |
|---|---|
| `workflow_instances` | The [view of workflow instances](workflow-views.md#workflow-instances), limited to the declared workflows. |
| `user_tasks` | The [view of user tasks](workflow-views.md#user-tasks), limited to the declared workflows. |
| `workflow_instances_of(user)` | The workflow instances of the declared workflows that the user takes part in: started by the user, with a task assigned to the user or to them as a delegate, or with a task in a lane whose role the user holds. |
| `model(name)` | The table of a declared data model. |
| `projection(name)` | The table of a declared projection, see the [projections reference](projections.md#reading-a-projection). |
| `projection_state(name)` | How far a declared projection is for each workflow instance. |

## Request for records

What a consumer, such as a table widget, sends along with a request for records.

| Parameter | Type and default | Meaning |
|---|---|---|
| `params` | JSON object, empty | The parameters of the source. |
| `limit` | number, 100 | The number of records per page, at most 200. |
| `offset` | number, 0 | The number of records to skip. |
| `sort` | text, by key | The order, as `<field>.asc` or `<field>.desc`. |
| `search` | text, none | Only records in which a field contains this text. |
| `f_<field>` | text, none | Only records whose field contains this text. Numbers and dates use `f_<field>_eq`. |

The answer.

| Field | Type | Meaning |
|---|---|---|
| `ITEMS` | list | The records of the page, each with its `key`, its `data` by field and the `actions` it offers. |
| `COUNT` | number | The number of records over all pages. |
| `model` | object | The label of the source and the description of its fields. |
| `data_model` | text or null | The data model whose records the source delivers. Such a record carries its `version` and opens with its versions and files. |
| `projections` | list | The declared projections, each with its `name` and `status`: `rebuilding`, `updating` or `up_to_date`. |

## Request for an aggregate

What a consumer, such as a key figure or a chart, sends along with a request for an [aggregate](../concepts/data-sources.md#aggregates).

| Parameter | Type and default | Meaning |
|---|---|---|
| `params` | JSON object, empty | The parameters of the source. |
| `measure` | text, `count` | `count`, `sum` or `avg`. |
| `field` | text, none | The declared field that `sum` or `avg` measures. A count takes none. |
| `group_by` | text, none | The declared field to group by. |
| `bucket` | text, none | `day`, `week`, `month` or `year`. The field in `group_by` then holds a time and is grouped by that span. |

The answer.

| Field | Type | Meaning |
|---|---|---|
| `groups` | list | One entry per group, each with `group` and `value`; a single entry without `group_by`. A time bucket is named like `2026-03-02`, `2026-W10`, `2026-03` or `2026`. |
| `more` | boolean | Whether the source has more groups than the answer holds. |
| `value_type` | text | How a value is displayed: as the measured field, or as a number for a count. |
| `value_format` | text | The format of the measured field, such as `currency:EUR`. |
| `group_type` | text | How a group is displayed. Empty for time buckets. |
| `group_values` | object | The labels of the groups, if the field in `group_by` declares labels for its values. Empty for time buckets. |
