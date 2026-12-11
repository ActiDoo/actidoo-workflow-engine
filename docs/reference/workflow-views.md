# Workflow views reference

This page is for extension developers who write data sources. It lists the columns of the two [workflow views](../concepts/workflow-views.md); what the views are and how they behave is explained there. A data source reaches them as `workflow_instances` and `user_tasks` of its resources, see the [data sources reference](data-sources.md).

## Workflow instances

One row per workflow instance.

| Column | Type | Meaning |
|---|---|---|
| `id` | UUID | The id of the workflow instance. |
| `workflow_name` | text | The name of the workflow. |
| `title` | text | The title of the instance, as the workflow wrote it. |
| `subtitle` | text | The subtitle of the instance, as the workflow wrote it. |
| `status` | text | `running`, `completed` or `cancelled`. |
| `has_error` | boolean | Whether a task of the instance is in error state. |
| `created_at` | date and time | When the instance was started. |
| `ended_at` | date and time | When the instance completed or was cancelled. |
| `created_by_id` | UUID | The user who started the instance. |
| `created_by_name` | text | The full name of that user. |
| `cancelled_by_id` | UUID | The user who cancelled the instance. |
| `cancel_reason` | text | The reason given for the cancellation. |
| `revision` | number | Counts up every time the instance is stored. |

An instance that was cancelled before release 0.1.47 has the status `completed`, see [Workflow instances](../concepts/workflow-views.md#workflow-instances).

## User tasks

One row per user task that a workflow instance reached.

| Column | Type | Meaning |
|---|---|---|
| `id` | UUID | The id of the task. |
| `workflow_instance_id` | UUID | The workflow instance the task belongs to. |
| `workflow_name` | text | The name of the workflow. |
| `task_name` | text | The id of the user task in the BPMN file. |
| `title` | text | The title of the task, as the workflow wrote it. |
| `lane` | text | The lane of the task, as the workflow wrote it. |
| `position` | number | The place of the task among the tasks of its instance. |
| `status` | text | `ready`, `completed`, `error` or `cancelled`. |
| `ready_at` | date and time | When the task became ready. Empty for a task that became ready before the engine recorded this. |
| `completed_at` | date and time | When the task was completed. |
| `assigned_user_id` | UUID | The user the task is assigned to. |
| `assigned_user_name` | text | The full name of that user. |
| `assigned_delegate_user_id` | UUID | The delegate who works on the task for the assigned user. |
| `completed_by_user_id` | UUID | The user in whose name the task was completed. |
| `completed_by_user_name` | text | The full name of that user. |
| `completed_by_delegate_user_id` | UUID | The delegate who completed the task for that user. |

A user task that was cancelled before the engine recorded ready times has no row, see [User tasks](../concepts/workflow-views.md#user-tasks).
