# Monitor projections

This guide is for operators. It shows where to see whether projections are up to date, what to do when updates fail, when to rebuild and how the history is limited. What a projection is and how it behaves is explained in [Projections](../../concepts/projections.md).

## See the state

Admin → Projections lists every projection with its state, the updates that wait, the oldest of them, the updates that failed and the time of the last success. The page is for users with the role `wf-admin`. Selecting a projection opens its failures and its history.

![The page of one projection: its state, the workflow instances for which it failed with the error of the last attempt, buttons to retry and to rebuild, and the history of its attempts.](../../img/admin-projections.png)

The command `python -m actidoo_wfe.cli projections status` prints the same. With `--json` it prints one object per projection, for a monitoring system to read.

| Sign | Meaning |
|---|---|
| Updates failed. | The function of the projection raised an error for some workflow instances three times. They are not tried again by themselves. |
| The oldest waiting update keeps getting older. | The background work does not keep up, or does not run. Check that the application runs and look at its log. |
| A rebuild does not advance. | The same. |

Projections do not hold up workflows. A failed or late update leaves the workflow instance as it is; only the derived rows are behind.

## When updates fail

1. Open the projection. The list shows each workflow instance with the error of the last attempt. The history shows the end of the error trace of each attempt, up to 4,000 characters.
2. Have the cause fixed. Usually it is the function of the projection or data it did not expect; the developers of the extension fix it and deploy.
3. Have the updates tried again: Retry for one instance, Retry all failed for all, or `python -m actidoo_wfe.cli projections retry <projection>`.

A failed update is also tried again when its workflow instance changes.

## Rebuild a projection

A rebuild derives the rows of every workflow instance anew. The engine starts one by itself for a new projection and after its definition changed. Request one yourself in these cases.

| Case | Why |
|---|---|
| A rolling update added or changed a projection. | Containers of the old version stored instances without asking for the new projection. |
| Workflow data was repaired directly in the database. | The engine did not notice the change. |

Use Rebuild on the page of the projection or `python -m actidoo_wfe.cli projections rebuild <projection>`. The rebuild runs in the background next to the ongoing updates. Until an instance is built anew, readers see its old rows.

## The history

Every finished attempt leaves an entry in the history, also the successful ones. An hourly cleanup removes entries that are older than `PROJECTION_HISTORY_RETENTION_DAYS`, the oldest ones beyond `PROJECTION_HISTORY_MAX_ROWS`, and those of deleted workflow instances. See the [settings](../../operations.md#projections).

The cleanup does not touch what is waiting or what failed. A failed update stays listed, and can be retried, after the entries of its attempts are gone.

## Related

- [Projections](../../concepts/projections.md) — what happens when, and what happens on failure
- [Projections reference](../../reference/projections.md) — the commands and the admin paths of the workflow BFF
- [Operations](../../operations.md) — deployment and settings
