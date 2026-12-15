# Projections reference

This page is for extension developers and operators. It lists how an extension registers a [projection](../concepts/projections.md), what its function receives, and the commands and paths for operating projections. How projections behave is explained on the concept page.

## Registration

The arguments of `register_projection` from `actidoo_wfe.wf.extensions`. It decorates the function of the projection.

| Argument | Type and default | Meaning |
|---|---|---|
| `name` | text, required | The name of the projection. It starts with a lowercase letter and holds lowercase letters, digits and underscores. |
| `workflow` | text, required | The workflow whose instances are projected. |
| `revision` | number, required | A whole number from 1. Raising it has the rows of every instance built anew. |
| `tables` | list of classes, required | The tables the projection writes. A table belongs to one projection. |

## Tables

A table of a projection is a class of the extension, built on `extension_model_base` and `ProjectionMixin` from `actidoo_wfe.wf.models`. The extension ships a migration for it, see [Migrations](../data-models.md#migrations).

| Column | Type | Meaning |
|---|---|---|
| `workflow_instance_id` | UUID | The workflow instance a row describes. Part of the primary key. The row is deleted with its instance. |
| `row_key` | text, up to 190 characters | Tells the rows of one instance apart. Part of the primary key. |
| any other | chosen by the extension | What the function derives. A column the function leaves out is empty. |

## The function

The function receives the stored state of one workflow instance and returns the rows that describe it: instances of the classes in `tables`, each with a `row_key`. The engine sets `workflow_instance_id`.

The state of the instance. Its type is `WorkflowInstanceState` from `actidoo_wfe.wf.extensions`.

| Field | Type | Meaning |
|---|---|---|
| `id`, `workflow_name`, `title`, `subtitle`, `status`, `has_error`, `created_at`, `ended_at`, `created_by_id`, `cancelled_by_id`, `cancel_reason`, `revision` | as in the view | The columns of the [view of workflow instances](workflow-views.md#workflow-instances). |
| `created_by_name` | text | The name in the profile of that user when the update runs, not a stored value. |
| `data` | dictionary | The data of the workflow as it was stored last. |
| `tasks` | list | The tasks the instance reached, in the order of the workflow. |

A task of the state.

| Field | Type | Meaning |
|---|---|---|
| `id`, `task_name`, `title`, `lane`, `position`, `status`, `ready_at`, `completed_at`, `assigned_user_id`, `assigned_delegate_user_id`, `completed_by_user_id`, `completed_by_delegate_user_id` | as in the view | The columns of the [view of user tasks](workflow-views.md#user-tasks). |
| `assigned_user_name`, `completed_by_user_name` | text | The names in the profiles of those users when the update runs, not stored values. |
| `is_user_task` | boolean | False for a technical step, such as a service task or an event. |
| `data` | dictionary | The data of the task as it was stored last. |

## Reading a projection

What a [data source](data-sources.md) that declares the projection gets from its resources.

| Resource | Meaning |
|---|---|
| `projection(name)` | The table of the projection. With several tables, `projection(name, table)` names the class. |
| `projection_state(name)` | One row per workflow instance with the columns below. |

The columns of `projection_state`.

| Column | Type | Meaning |
|---|---|---|
| `workflow_instance_id` | UUID | The workflow instance the row is about. |
| `status` | text | `pending`, `failed` or `current`. |
| `processed_revision` | number | The revision of the workflow instance that the published rows describe. |
| `processed_projection_revision` | number | The revision of the projection that the published rows were built with. |
| `processed_at` | date and time | When the rows were published last. |

The status of an instance in `projection_state`.

| Status | Meaning |
|---|---|
| `pending` | An update is waiting. The rows show an earlier state, or there are none yet. |
| `failed` | The update failed three times and waits for a retry or for the next change. |
| `current` | The rows show the instance as it was stored last. |

## Commands

The commands of `python -m actidoo_wfe.cli projections`.

| Command | Meaning |
|---|---|
| `status` | Lists every projection with its revision and state, the updates that wait or failed, and the last success. |
| `status --json` | Prints the same as one JSON object per projection. |
| `failures <projection>` | Lists the workflow instances for which the projection gave up, the latest first, with the error of the last attempt. |
| `failures <projection> --limit <n>` | Lists at most `n` of them, 50 unless given. |
| `retry <projection>` | Has every failed update of the projection tried again. |
| `retry <projection> --instance <id>` | Has the failed update of one workflow instance tried again. |
| `rebuild <projection>` | Has the rows of every instance built anew. |
| `check <projection>` | Runs the function for every instance of the workflow without writing, lists the instances that fail and ends with exit code 1 if there are any. |

## REST

Admin paths of the workflow [BFF](../glossary.md#bff). Every path needs the role `wf-admin` and the client version of [ADR 011](../adr/adr_011_bff_contract_version.md).

| Method and path | Meaning |
|---|---|
| `GET <API_PATH>/wfe/bff/admin/projections` | Every projection with its revision, its state, the progress of its rebuild, the updates that wait or failed, and the last success. |
| `POST <API_PATH>/wfe/bff/admin/projection_failures?projection=<name>` | A page of the workflow instances for which the projection gave up. |
| `POST <API_PATH>/wfe/bff/admin/projection_runs?projection=<name>` | A page of the finished attempts of the projection. |
| `POST <API_PATH>/wfe/bff/admin/retry_projection` | Has failed updates tried again. The body names the `projection` and, optionally, one `workflow_instance_id`. |
| `POST <API_PATH>/wfe/bff/admin/rebuild_projection` | Has the rows of every instance built anew. The body names the `projection`. |

## Settings

The settings for projections are listed with the other [settings](../operations.md#projections).
