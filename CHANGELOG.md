# Changelog

All notable changes to the ActiDoo Workflow Engine are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
releases correspond to the git tags of this repository.

## [Unreleased]

### Added

- **When** a department needs its own overview of running workflows, for
  example all expense claims with their state and who worked on them:
  - Before: the engine had only its fixed lists: tasks, "My workflows" and
    the Data page. Another view meant a change to the engine and its
    frontend.
  - Now: an extension defines pages in Python. A page shows the records of a
    data source in a table, takes inputs such as a status or a day, and shows the
    course of the selected workflow instance: its user tasks, who worked on
    each and when. Where the data source allows it, a completed task opens
    the form that was submitted, for reading only, with its files. A record
    can offer follow-up workflows, and a page can carry a button that starts
    a workflow. Key figures and charts show counts, sums and averages over
    the same records, and tabs and columns arrange the page. Days count in
    the zone `TIME_ZONE` (default UTC), which such a page names. A paragraph
    holds a text for the reader, and an expander a section the user opens
    and closes. A field can
    give its values labels, so a status shows as "Running" in the language
    of the user while the record keeps `running`. A data source
    is a query that decides which records each user gets; it reads two new
    database views of workflow instances and their user tasks, and the data
    models it declares. Extensions group pages and workflow starts into menu areas. See
    `docs/guides/extension-developers/build-a-page.md`.

- **When** a user starts a workflow in an area and works on its tasks:
  - Before: the start led out of the area into the task list, with all
    tasks of the user beside the form.
  - Now: the area asks before it starts the workflow from its navigation.
    The first task then opens inside the area, beside the navigation. Below
    the navigation the area lists the workflow instances with a task for
    the user ("My tasks"), for the workflows the area is about, with a
    search. After a task is submitted the user stays in the area. See
    `docs/concepts/areas.md`.

- **When** an overview needs values that only the data of a workflow holds,
  or that have to be computed, such as how long an approval took:
  - Before: such values could be read by restoring every workflow instance,
    or a workflow had to write them into a data model while it ran.
  - Now: an extension registers a projection, a function that derives rows
    from the stored state of a workflow instance. The engine keeps the rows
    in tables of the extension and brings them up to date in the background
    after every change of an instance. A change of the function rebuilds the
    rows of all instances. A failing projection never stops a workflow;
    administrators see what waits and what failed under Admin → Projections
    and with `python -m actidoo_wfe.cli projections`, and can retry or
    rebuild there. Data sources read the tables and tell how current they
    are. See `docs/guides/extension-developers/define-a-projection.md` and
    `docs/guides/operators/monitor-projections.md`.

### Changed

- **When** an operator updates a deployment to this release:
  - Before: an update could roll out with containers of both releases
    running side by side for a while.
  - Now: stop all containers of the previous release before the first
    container of this release starts. This release stores three things with
    every workflow instance that the previous release does not maintain:
    whether one of its tasks is in error state, a revision counter, and
    when a user task became ready. A container of the previous release that
    stores an instance after the migration leaves them stale until the
    instance is stored again. See `docs/operations.md`.

- **When** a developer extracts or updates translation catalogs:
  - Before: the commands had an entry point of their own,
    `python -m actidoo_wfe.wf.cli_i18n`, apart from the other developer
    commands.
  - Now: they are a group of the developer CLI, for example
    `python -m actidoo_wfe.cli i18n extract <workflow>`. The earlier call
    still works for the workflow commands.

- **When** a user looks for the records of a data model:
  - Before: the menu had the item "Data" with a list of all data models.
  - Now: a data model no longer appears in the menu by itself, and links
    to `/data/<model>` no longer open. An extension registers a data source
    that delivers the records of the model (`model=`) and a page that shows
    them (`record_overview`), then adds the page to an area with
    `page_entry`. Replace links to `/data/<model>` with the address of the
    page.

- **When** an extension decides who reads the records of a data model:
  - Before: the model declared it itself, with
    `api=WorkflowDataApiConfig(...)`: `read_roles`, `row_filter`, `fields`
    and `actions`.
  - Now: a data model only stores. A data source declares the fields and
    the actions, and its function decides which records a user gets; the
    roles of the page decide who opens it. `register_data_model` takes no
    `api=`. `WorkflowDataApiConfig`, `READ_ALL_WORKFLOW_USERS` and
    `add_workflow_participant_filter` are gone; a source reads the workflow
    instances a user takes part in with `src.workflow_instances_of(user)`.
    `FieldDef`, `ActionDef` and `requires_role` come from
    `actidoo_wfe.wf.service_data_sources`. `FieldDef` no longer takes `compute` or
    `include_in_table`, `include_in_detail` and `include_in_csv`: a source
    computes in its query, and the page names the columns of its table.

- **When** a developer translates the labels of a data model:
  - Before: the engine looked for a catalog next to the model module,
    `i18n/locales/<locale>/LC_MESSAGES/<Model>.po`, and the commands
    `i18n extract-datamodels` and `i18n update-datamodel` maintained it.
  - Now: the labels are those of the data source that delivers the
    records. The extension registers the catalog under an id
    (`register_catalog`) and the source names it (`catalog=`).
    `i18n extract-catalog <id>` and `i18n update-catalog <id> <locale>`
    maintain it, together with the pages that name the catalog. A source
    without a catalog shows its labels as written.

- **When** the browser application loads the records of a data model:
  - Before: it called `<API_PATH>/wfe/bff/user/workflow-data/`.
  - Now: these routes are gone. Records, versions, files and the CSV
    export are read through the page:
    `<API_PATH>/wfe/bff/user/pages/<page>/sources/<source>/...`.

- **When** the engine starts and brings its database up to date:
  - Before: it ran the migrations, which create and change tables.
  - Now: a migration also creates two database views,
    `workflow_view_instances` and `workflow_view_user_tasks`. The setup of
    a fresh database creates them as well. The database user needs the
    `CREATE VIEW` privilege in addition.

### Fixed

- **When** a page shows when a version of a record was written, or the
  admin area shows when a number of a range was issued last:
  - Before: the time came without a time zone, and the browser took the UTC
    time for local time: in Germany it showed one or two hours too early.
  - Now: the time comes as UTC, and the browser shows it in the local time
    of the user. The tables of extensions stay as they are. In a service
    function, `created_at` of such a row now carries its time zone (UTC).
    Extension code that compares it with a time without a zone, or
    subtracts one from the other, no longer works and has to use a time
    with a zone.

- **When** a workflow is installed but not activated in `WORKFLOWS`:
  - Before: the list of workflows to start left it out, but a start request
    that named it was carried out for a user with a start role.
  - Now: the start is refused, as for a workflow the user has no start role
    for.

- **When** a table of records filters a whole number by `0`:
  - Before: the filter was ignored and the table showed all records.
  - Now: `0` filters like any other number.

## [0.1.49] - 2026-12-11

### Security

- **When** the engine reads or writes JSON, for example request bodies, API
  responses and service task results:
  - Before: it used orjson, which has unpatched critical vulnerabilities
    and no fixed release.
  - Now: it uses meteorjson, the API-compatible fork by Trail of Bits that
    contains the fixes. Workflow projects that import `orjson` themselves
    must switch to `meteorjson`, because orjson is no longer installed.

## [0.1.48] - 2026-11-27

### Fixed

- **When** a `hide-if` mixes fields from different levels with `or` or `and`,
  for example a field of a list row and a field outside the list:
  - Before: the server looked for all fields on the level of the first one.
    It hid or required the wrong fields: a visible field in a list row could
    lose what the user entered, or a hidden required field blocked the submit.
  - Now: each comparison is checked on its own level, including nested
    combinations of `or` and `and` and conditions across more than two levels.
    Such a condition may contain at most 10 comparisons; more raise an error.

## [0.1.47] - 2026-11-24

### Added

- **When** an administrator looks at the task data on the admin details page
  of an instance:
  - Before: the data was only shown as JSON text.
  - Now: the data can be shown as a collapsible tree. "Edit JSON" returns to
    the text editor.

- **When** a text field must have a certain format, e.g. a cost center
  `CC-1234`:
  - Before: the Modeler's "Custom regular expression" was ignored. The form
    accepted any text, and a wrong value was only found later in the process.
  - Now: the regex is checked by the server on submit. Typing remains unrestricted.
    The custom property `pattern_message` on the field sets the error the
    user sees, e.g. "Cost center like CC-1234"; it is translatable like a
    label. Without it a generic "expected format" message is shown, never the
    regex itself. Patterns use Python regex syntax; invalid patterns are rejected
    when the form is loaded.

- **When** a number field has a minimum or maximum set in the Modeler, e.g.
  a quantity from 1 to 10:
  - Before: the limits were ignored. The form accepted any number.
  - Now: the limits are checked on submit. A FEEL expression as a limit is
    not supported, also not for the minimum or maximum length of a text
    field; such a form is rejected when it is loaded.

- **When** a validation function checks a field inside a dynamic list:
  - Before: the function did not know which row it was called for. It had to
    check all rows, and one invalid row marked the field in every row.
  - Now: `vth.value` holds the checked value, `vth.key` the field name and
    `vth.path` the full path including the row index. The function is called
    once per row and an error marks only that row. Existing validation
    functions keep working unchanged.

- **When** a link to the engine is shared, e.g. in a chat:
  - Before: every environment showed the same title "Workflow Engine", so the
    reader could not tell whether the link pointed to DEV, QAS or production
    and often opened the wrong one from their bookmarks.
  - Now: the environment variable `PAGE_TITLE` sets the browser tab title,
    e.g. "Workflow Engine QAS". Unset keeps "Workflow Engine".

- **When** an administrator wants to get rid of a workflow instance, for
  example one that was started by mistake to test on production:
  - Before: the instance could only be cancelled. It stayed in the lists and
    in the statistics. Deleting was only possible for the assigned user of a
    form with `can_user_delete_workflow`.
  - Now: users with the role `wf-admin` can delete an instance on its admin
    details page, running or finished. The instance is removed with all its
    tasks and attachments. The dialog asks to type a confirmation word
    first. Workflow owners can still only cancel.

### Changed

- **When** a form contains static texts, e.g. a hint or a heading, and a user
  submits it:
  - Before: every static text left an empty technical entry such as
    `Field_1aff9sg: null` in the task data, also inside dynamic lists.
  - Now: static texts add nothing to the task data. Instances submitted
    before this release keep their entries. Results of service tasks are
    still stored, also when they are `null`.

- **When** a user resets a form to its initial state or leaves the user
  settings with unsaved changes:
  - Before: the buttons read "Cancel / Reset" and "Stay / Leave". It was not
    clear at first sight which button keeps the data.
  - Now: they read "Keep / Reset" and "Stay / Discard changes", and the
    unsaved-changes text says what happens: "If you leave, your changes will
    be discarded." The admin user details page uses the same dialog.

- **When** a user presses Enter in a single-line field of a task form:
  - Before: the form was submitted, as if the submit button had been
    clicked.
  - Now: nothing happens. A task is only submitted with its submit button.
    Enter in a multi-line field still adds a line break.

- **When** a workflow is cancelled, by a user from a form or by an
  administrator:
  - Before: nobody could tell later who cancelled it and why. In the
    workflow lists a cancelled workflow looked like one that had finished
    normally.
  - Now: cancelling asks for a reason, which is required. The workflow
    stores who cancelled it and the reason; the time is its completion time.
    "My workflows" and the admin workflow list show a cancel icon instead of
    the check mark, with who and why as tooltip. The admin details page
    shows both as well. Workflows cancelled before this release show no
    cancel icon.

### Fixed

- **When** a select inside a dynamic list uses `depends_on` on a field of
  the same row, e.g. a cost center that depends on the department of that
  row:
  - Before: the select did not react to the field of its own row, and the
    `options_function` did not see that row's values. An edit made shortly
    after the options were loaded could keep a selection that no longer
    fit.
  - Now: the select reacts to the field of its own row, and the
    `options_function` sees that row's values. Changing the field resets
    the selection, also right after the options were loaded. The list
    overview shows the labels of each row's own options.

- **When** a workflow author runs `python -m actidoo_wfe.wf.cli_i18n` for a
  workflow that an extension provides:
  - Before: `extract` and `update` failed with "No workflow named ... found",
    and `extract-all` and `update-all` skipped the workflows of extensions.
  - Now: every command of the i18n CLI loads the installed extensions first
    and finds their workflows.

- **When** a text in a form contains a FEEL expression `{{ … }}` that spans
  several lines:
  - Before: the expression was shown as plain text instead of its result.
  - Now: the expression is evaluated, as in the Camunda Modeler.

- **When** a user copies a workflow instance and a field of its first form
  became required after the instance was completed:
  - Before: the copy failed with "Could not copy workflow."
  - Now: the preview opens and the copy can start. The first task shows the
    copied values and the user must fill the required field to submit it.

- **When** a workflow assigns a business number before its first form and a user
  opens the copy preview:
  - Before: preparing or reopening the preview could consume numbers for
    instances that were never saved.
  - Now: only starting the copy records its number. A number shown in the
    preview is provisional until the user starts the workflow.

- **When** a workflow issues a business number in a step in which task
  notifications are already pending, e.g. when one message continues several
  workflows:
  - Before: the pending notification mails could be sent as soon as the
    number was issued, before the step was saved. If saving failed afterwards,
    the mails had already gone out.
  - Now: notifications are sent only after the step is saved. If saving
    fails, none are sent.

### Security

- Backend: bumped `authlib` from 1.7.1 to 1.9.8, `joserfc` from 1.7.5 to
  1.8.0, `dnspython` from 2.8.0 to 2.9.2, `idna` from 3.13 to 3.20, `mako`
  from 1.3.12 to 1.4.3 and `pydantic-settings` from 2.14.0 to 2.16.3.

## [0.1.46] - 2026-11-04

### Fixed

- **When** an extension keeps its own settings in the same dotenv file as the
  engine:
  - Before: a key the engine did not know stopped the backend with a
    validation error.
  - Now: unknown keys in dotenv files are ignored, like unknown OS environment
    variables.

### Security

- Backend: bumped `starlette` from 1.0.0 to 1.7.0, `python-multipart` from
  0.0.27 to 0.0.32, `anyio` from 4.13.0 to 4.14.2, `cryptography` from 47.0.0
  to 50.0.2, `urllib3` from 2.7.0 to 2.8.0, `joserfc` from 1.6.4 to 1.7.5 and
  `certifi` from 2026.4.22 to 2026.10.19.
- Frontend: bumped `axios` from 1.15.2 to 1.20.0 and refreshed the transitive
  dependencies `react-router`, `react-router-dom`, `preact`,
  `follow-redirects`, `form-data` and `fast-uri` to patched versions.

## [0.1.45] - 2026-10-08

### Added

- **When** a user needs the values of one column of a dynamic list in
  another program:
  - Before: the overview of the list only showed the values. The user had to
    copy them one by one.
  - Now: a copy icon in the column header copies the whole column, one value
    per line, as Excel does. It can be pasted into Excel or SAP. File columns
    have no copy icon.
- **When** a form needs a file upload:
  - Before: only a text field with the custom property
    `custom_type: attachment_single` or `attachment_multi` became an upload
    field. The Modeler's file picker showed up as a plain text field. The
    allowed file types could not be limited.
  - Now: the Modeler's file picker is an upload field for one or several
    files. Required, disabled and hide-if work as for other fields. Its
    "Supported file formats" limits the file types: the browser offers only
    those files, and on submit the server checks each file's name and
    declared type. A text field upload takes the same list as the custom
    property `accept`. A FEEL expression in "Upload multiple files" or
    "Supported file formats" makes the workflow fail to load.
- **When** a service task sends a mail that other people should get a copy
  of:
  - Before: a mail had only direct recipients.
  - Now: `sth.send_mail` and `sth.send_text_mail` take cc recipients, one
    address or a list, together with `recipients_see_each_other=True`. The
    mail then goes out once to all recipients, so everyone sees who got it.
    Cc without that flag fails. Empty cc values are ignored. When the
    recipient override of a test system is on, the cc recipients are
    dropped too.
- **When** a service task sends a mail that someone should get a hidden copy
  of, for example an archive mailbox:
  - Before: there was no bcc.
  - Now: `sth.send_mail` and `sth.send_text_mail` take bcc recipients, one
    address or a list. Nobody sees them. They get a copy of every mail that
    goes out: one mail with `recipients_see_each_other=True`, otherwise one
    per recipient. The recipient override drops them like cc.
- **When** a mail from a service task should show a long link, for example
  to a OneDrive or SharePoint document:
  - Before: mails were plain text. The long link stood in the text as it is.
  - Now: the service task can write the body in Markdown or HTML (ADR 014).
    A link can then have a short text. A Markdown body is sent as HTML,
    together with the Markdown text for mail programs without HTML. HTML
    typed into a Markdown body shows as text, and `javascript:` links are
    dropped. `sth.escape_markdown` makes a form value show exactly as typed;
    a web address in it stays a link. Plain-text mails and the engine's own
    notification mails do not change.

### Changed

- **When** a select gets its options from a file or a function:
  - Before: it showed at most 15 options (or `options_limit`). Other matches
    appeared only after typing a search.
  - Now: it loads 50 options at a time (or `options_limit`) and loads the
    next ones when the user scrolls to the end of the list.
    `options_limit: 0` still loads all options at once.
- **When** the fields of a form row have a width set in the Modeler:
  - Before: the width was ignored. The fields shared the row equally, and a
    row of four fields showed one field per line.
  - Now: each field gets its width from the Modeler. Fields without a width
    share the rest of the row; a row of four such fields sits side by side.
    On small screens every field still takes the full width.
- **When** a text view contains Markdown headings:
  - Before: headings of level 4 to 6 had the same small size and looked much
    like field labels.
  - Now: every level has its own size or style, so headings stand out from
    field labels.
- **When** someone looks at a completed task or at the details of a workflow
  instance:
  - Before: the task did not show when it was completed. The admin details
    page did not show when the instance was started or completed.
  - Now: the task header shows the date and time the task was completed. On
    the admin details page, the task list shows date and time for each
    completed task, and the header shows when the instance was started and
    completed.
- **When** a workflow test checks sent mails with the `mock_send_text_mail`
  fixture:
  - Before: it recorded subject, content, recipients and attachments of
    plain-text mails.
  - Now: it records mails of every body format, and also their body format,
    cc and bcc recipients and `recipients_see_each_other`.
- **When** a mail goes to several recipients over the SMTP transport:
  - Before: it went out as one mail, so every recipient saw all addresses.
    The Graph transport sent one mail per recipient.
  - Now: SMTP also sends one mail per recipient. `recipients_see_each_other=True`
    sends one mail to everyone, with both transports.
- **When** a mail has no recipient left, for example only empty addresses:
  - Before: Graph sent nothing and reported success; SMTP handed a mail with
    an empty recipient to the server.
  - Now: neither transport sends anything. The engine logs a warning, and
    `sth.send_mail` returns `False`.

### Fixed

- **When** a request fails with an unexpected error:
  - Before: the server answered with the full traceback, including file
    paths and source lines.
  - Now: it answers `500 Internal Server Error` only. The traceback is still
    in the server log. Errors in service tasks are not affected; they are
    shown on the erroneous task as before.
- **When** a user downloads a task's file through the admin interface:
  - Before: every logged-in user could download any file of any task, given
    the task id and the file hash.
  - Now: only an administrator of that workflow gets the file. Everyone else
    gets 403.
- **When** a user exports a data table as CSV or downloads a file from it:
  - Before: since 0.1.42 the server refused the request, because the browser
    opens it directly and cannot send the client version (ADR 011).
  - Now: both work again. They only read, so they need no version.
- **When** a user clicks or tabs into a number field that already has a
  value:
  - Before: typing added to the value, so the user had to delete it first.
  - Now: the value is selected, so typing replaces it.
- **When** a user empties a number field that has a default value:
  - Before: the default came back at once, so the field could not be emptied.
  - Now: the field stays empty while the user is in it. The default comes
    back only when the user leaves the field empty.
- **When** a workflow was renamed and an admin opens the statistics page:
  - Before: the graph labelled the workflow with the title stored on one of
    its instances, often the old name.
  - Now: the graph shows the current, translated title, like the table below
    it. A workflow whose definition is gone keeps the title stored on its
    newest completed instance.
- **When** a user who does not administer a workflow asks the server for the
  data of the statistics graph:
  - Before: the server returned the completed instances of all workflows to
    every logged-in user.
  - Now: it returns only the workflows the user administers, as global admin
    or as workflow owner, like the other admin lists.
- **When** the last step of a workflow fails and no end event follows it:
  - Before: the instance was shown as completed. An administrator's retry of
    the step ended in a server error.
  - Now: the instance stays open until the step succeeds or the instance is
    cancelled. The retry works, and the instance is completed once the step
    succeeds.
- **When** a user unassigns a task that is already completed:
  - Before: in some delegate cases the task header still offered "Unassign
    from me", and the request ended in a server error.
  - Now: the task header does not offer it for a completed task. A request
    that still arrives is refused, and the page says that the task is already
    completed.
- **When** an administrator cancels a workflow instance that is already
  finished:
  - Before: the server reported success and marked the instance as
    unsuccessful.
  - Now: the server refuses it, and the page says that the workflow is already
    finished. The admin details page no longer offers the button for a
    finished instance.
- **When** an administrator cancels a workflow instance while another request
  is still working on it:
  - Before: the cancel ended in a server error.
  - Now: the page says that the workflow is busy and asks to try again.

## [0.1.44] - 2026-09-23

### Changed

- Translations: the engine reads the `.po` catalogs directly and keeps them in
  memory, keyed by the file's modification time. There is no `.mo` file and no
  compile step any more; a saved `.po` takes effect on the next form load
  (workflow titles are cached until restart). A
  workflow project only has to list `workflows/**/*.po` in its package data,
  as the template now does. The pytest plugin collects every `.po` as a test
  of its own, so a file that cannot be parsed fails the test run instead of
  the deployment.

### Fixed

- Engine image: the global mail catalog was not part of the wheel, so every
  mail went out untranslated. The `.po` files are packaged now.

### Removed

- The `compile-all` command of `actidoo_wfe.wf.cli_i18n` and the functions
  `compile_po_to_mo`, `compile_all` and `compile_global_catalog`. Drop the
  call from your build; nothing replaces it.

## [0.1.43] - 2026-09-14

### Added

- Number ranges: a workflow can issue running business numbers - case,
  ticket or document numbers - without a hand-built counter (ADR 012). A
  range is a data model the project owns; the engine guarantees that a number
  is issued exactly once, also when instances run in parallel or an
  administrator re-runs a step.
- Admin: a page per number range shows which number went to which workflow
  instance and step, and when. Visible to global administrators and to the
  owners of the workflows that declare the range.
- Task deadlines: a user task in the BPMN can carry the properties `urgency`
  and `critical`, in days after the task became ready. Open tasks show a
  yellow or red clock once a threshold is passed, with the date in the task's
  info popover. The dates are fixed when the task is created; a later change
  of the workflow definition leaves running tasks alone.
- `EMAIL_REQUEST_TIMEOUT_SECONDS`: a limit for every call while sending mail,
  default 30 seconds. An unresponsive mail gateway no longer holds a workflow
  instance forever.

### Changed

- Task pages reworked: open and completed tasks are one list per tab with
  title, subtitle and an info popover (start date, instance id, deadline); the
  selected task is highlighted. Submit sits bottom right in a sticky bar,
  Reset and Delete bottom left; a workflow is deleted from there after a
  confirmation.
- "My workflows" is one list instead of separate "in progress" and
  "completed" tabs, sortable by state, with an option to show the instance id.
- One type scale and one page header across the app; icon-only buttons share
  one outlined look; link colors follow the branding palette; the focus ring
  on tabs and list items shows for keyboard focus only.
- Data tables: when a row's actions would not fit side by side, the column
  shows a menu instead.
- Instance subtitles may be up to 255 characters (was 50); lists clamp them
  to two lines.
- Admin: the non-functional "Skip tasks" button is gone.

### Fixed

- Admin retry of an erroneous task: the answer now tells the truth. A step
  that fails again returns 409 and keeps its new error message; a step that
  ran while a later step failed says so instead of blaming the retried step;
  a step already completed by an earlier request, or an instance still busy
  with the first retry, returns 409 instead of a server error. The frontend
  names the case and reloads the task.
- Dynamic lists: the collapsed row overview no longer shows fields that a
  `hide-if` condition hides for that row.
- Task header: lane roles without a trailing separator, "-" when no role is
  assigned.
- A second click on Delete while the first request is still running is
  ignored.

## [0.1.42] - 2026-09-02

### Added

- BFF contract-version check: the server refuses requests from clients whose
  BFF contract version does not match, so stale browser tabs fail fast instead
  of misbehaving; clients can explicitly opt out of the check.
- Browser-mode frontend test suite: workflow forms are exercised in a real
  browser (Vitest + React Testing Library) against a fake BFF, with form
  fixtures generated by a backend CLI command and verified in CI.

### Changed

- Documentation: the handbook was rewritten around building and operating a
  workflow project (still work in progress - treat it as a draft), and the
  docs build moved from MkDocs Material (end of life) to Sphinx with MyST
  and Furo.
- UI: secondary buttons use a gray design, and the abort action is
  labelled "Cancel".
- Engine: a file is saved only if the form has a place for it and the
  submission is accepted. Files sent into a field that is disabled, hidden or
  unknown, and files sent with a submission that is then rejected, are no
  longer saved at all. This closes a way to put arbitrary files into an
  instance's attachment list.


### Fixed

- Engine: dynamic-list rows could pick up values that belong to other rows.
  On submission the server merges stored, server-owned values (for example
  disabled fields) back into the submitted rows — and it matched rows by
  position. After deleting or reordering a row, those values therefore
  landed in the wrong rows, and a newly added row silently lost them. Rows
  now carry a stable id and are matched by it (ADR 010), which also makes
  deleting and reordering safe. Consequence: clients must send rows back
  with the ids they received — list submissions without row ids are
  rejected. Regression test:
  `test_row_identity_flow.py::test_deleting_a_middle_row_keeps_hidden_values_on_their_own_rows`.

- Engine: a `hide-if` condition on a whole dynamic list or attachment list
  was ignored. A hidden list could still demand its minimum number of items
  and block the submit, and data sent for it was stored even though the list
  was hidden. Hidden lists are now treated like hidden single fields: while
  hidden, nothing is demanded and nothing is stored. Regression tests:
  `test_validation_hide_if.py::test__hidden_list_does_not_enforce_min_items`
  and `::test__rows_submitted_for_a_hidden_list_are_stripped_without_error`.

- Engine: `this.` and `parent.` in `hide-if` conditions could silently read
  the wrong field. When the named row had no such field — a typo, or the
  field only exists further up — the server kept searching upwards and used
  a same-named field from an enclosing row or the top level. Example:
  `=this.flag = false` in a nested row, where `flag` only exists in the
  outer row — the server read the outer `flag`, hid the field and stripped
  its value, while the browser reads `this.flag` as empty and kept showing
  the field. Now `this.` and `parent.` look only at the level they name; a
  field that is absent there reads as `null`. Plain names without a keyword
  keep the old upward search. Regression test:
  `test_validation_hide_if.py::test__this_reference_does_not_reach_into_an_outer_row`.

- Engine: when two requests changed the same workflow instance at the same
  time (for example two tasks completed in parallel), both read the same
  stored state and the write that finished last silently discarded the
  other's changes. The instance row is now locked for every
  read-modify-write, so changes are applied one after the other.
  Regression test:
  `test_instance_concurrency.py::test_overlapping_submits_on_one_instance_do_not_discard_each_other`.

- Frontend: clicking Submit could do nothing at all — no error message, no
  submission. This happened when a required field sat inside a dynamic list
  row that had become hidden: the field was still validated, but not
  rendered, so its error had no place to appear. Validation errors of hidden
  fields are now discarded on submit, and hidden fields read as `null` in
  list-row conditions, matching the server. Regression test:
  `test-flow-dynamic-list-hidden.test.tsx` — "submits although a hidden
  inner list carries an empty required field".

- Frontend: the open-tasks list could show outdated entries — finished tasks
  still listed, new ones missing — because it kept showing the list cached
  from the last visit. It now reloads whenever the view is opened, keeping
  the old entries on screen until the fresh ones arrive. Regression test:
  `task-list-after-admin-change.test.tsx` — "shows a task the admin
  assigned to themselves after returning to the list".

- Engine: files were saved before the submission was checked. A rejected
  submission therefore left its file attached to the instance, where it stayed
  until that task was submitted successfully — the cleanup that would have
  removed it runs after the check the submission failed. A file sent into a
  field that the current step only displays turned up twice in the attachment
  list. Files are now saved after the submission is accepted. A file whose
  data URI the engine cannot read is reported as an error as well — it used to
  be dropped in silence, which left the old file in place under the new file's
  name. Regression tests: `test_upload7.py`, `test_bff_user.py`.

- Engine: a submission from someone who may not work on the task — like any
  request for a task the caller cannot access — now answers 403 instead of a
  server error. Such a request is also refused before its payload is read.

### Security

- Bumped `urllib3` from 2.6.3 to 2.7.0.

## [0.1.41] - 2026-07-24

Last release before this changelog was introduced. See the git history for
earlier changes.

[Unreleased]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.49...HEAD
[0.1.49]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.48...v0.1.49
[0.1.48]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.47...v0.1.48
[0.1.47]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.46...v0.1.47
[0.1.46]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.45...v0.1.46
[0.1.45]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.44...v0.1.45
[0.1.44]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.43...v0.1.44
[0.1.43]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.42...v0.1.43
[0.1.42]: https://github.com/ActiDoo/actidoo-workflow-engine/compare/v0.1.41...v0.1.42
[0.1.41]: https://github.com/ActiDoo/actidoo-workflow-engine/releases/tag/v0.1.41
