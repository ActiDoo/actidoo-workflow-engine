# Pages

This page is for extension developers and architects. It explains what a page is, how the page function and its blocks work together, and who gets to see what. How to build a page step by step is in the guide [Build a page](../guides/extension-developers/build-a-page.md). How a page gets into the menu is on [Areas](areas.md).

## What a page is

A [page](../glossary.md#page) is a view in the web UI that an extension defines in Python. The extension registers a page function. The function describes the page by calling [blocks](../glossary.md#block): inputs, table widgets, a timeline. The engine draws every page with the same renderer, so a page needs no frontend code.

All data on a page comes from [data sources](data-sources.md). A page names the sources it uses when it is registered.

## How a page is rendered

1. The browser asks for the page and sends the values from the address of the page.
2. The engine checks that the user may open the page.
3. The engine runs the page function. Each input returns its current value, each table widget its selected record. The function uses these values for the blocks that follow.
4. The engine answers with the list of blocks.
5. The browser draws the blocks. A table widget, a key figure and a chart then ask for their data in requests of their own.

The engine keeps no state for a page. Inputs and selections live in the address of the page. When one of them changes, the browser asks for the page again and the function runs again. Paging, sorting, searching and filtering a table do not run the function again; they reload the records of that table.

Because the state is in the address, a reload keeps the view, and a link opens the same view for someone else as far as that person may see it.

## Blocks

| Block | What it shows | What the function gets back |
|---|---|---|
| Selection | An input with a fixed set of options. | The value of the chosen option. |
| Text input | An input for a line of text. | The text that was entered. |
| Date input | An input for a day. | The chosen day, or nothing. |
| Checkbox | An input that is on or off. | Whether it is on. |
| Tabs | A row of tabs. The blocks that follow are the content of the selected tab. | The value of the selected tab. |
| Heading | A heading above the blocks that follow. | Nothing. |
| Paragraph | A text for the reader, such as a hint or an explanation. | Nothing. |
| Expander | A section the user opens and closes, with the blocks inside it. | The section to put blocks into. |
| Columns | Blocks side by side. Where the window is too narrow they follow one another. | The columns to put blocks into. |
| Table widget | The records of a data source, with paging, sorting, search and column filters. A record shows the follow-up workflows it offers. | The selected record, or nothing. |
| Key figure | One number over the records of a data source: their count, or the sum or the average of a field. | Nothing. |
| Chart | One value per group of records: bars for the values of a field, columns or a line for days, weeks, months or years. | Nothing. |
| Timeline | A list of things that happened, each with a title, a person, a state and its times. | Nothing. |
| Task form | The form of a completed user task as it was submitted, for reading only, with its files. | Nothing. |
| Start of a workflow | A button that starts a workflow and opens its first task. Shown only to users who may start the workflow. | Nothing. |

![The figures of a page: four key figures in a row, below them a chart of amounts per category and, twice as wide, a chart of claims per month.](../img/page-expense-figures.png)

*The second tab of the demo page. The inputs above the tabs narrow the table of the first tab and these figures alike.*

A page can start workflows and changes nothing else. A block runs no code of the extension when it is clicked.

Tabs are an input. The page function gets the selected tab and calls the blocks of that tab only, so what the other tabs show is not built.

A [key figure](../glossary.md#key-figure) and a [chart](../glossary.md#chart) show an [aggregate](data-sources.md#aggregates) of a data source. They take the parameters of the source as a table widget does, so an input can narrow all of them at once.

A table widget, a key figure or a chart that names a field or a parameter which its data source does not declare is a mistake in the page. The page is not shown, and the error names the page, the block and what does not fit.

An input takes its value from the address of the page.

| Case | Behaviour |
|---|---|
| The user has not filled in the input. | The input returns its default. |
| A selection or a row of tabs has no default. | The first option is the default. |
| A text input or a date input has no default. | The default is the empty text, or no day. |
| A checkbox has no default. | It is off. |
| The user emptied a text or date input. | The input returns the empty text, or no day. The default does not apply. |
| The address holds a value the input cannot take: an option the selection does not have, a text that is too long, something that is no day, or a checkbox that is neither on nor off. | The input returns its default. |

Days are counted in one time zone for all users, so that everyone sees the same figures. A page with a date input or a chart over time names that zone below its blocks.

The [course](../glossary.md#course) of a workflow instance is a component: a function that the engine ships and that calls the timeline block. A page calls it with the selected record of a table widget. The data source of that table names the workflow instance each record belongs to. Where the data source grants access to task data, each completed user task in the course opens its form. While no record is selected, or the selected record has no workflow instance, the course shows nothing. The page can name a text that stands under the title of the course instead (`empty`), for example while no record is selected.

The stored form determines which submitted fields are visible. If a choice label is unavailable, the form shows the stored value.

A browser that meets a block type it does not know shows a note in its place and draws the rest of the page.

The arguments of every block are listed in the [reference](../reference/pages.md).

## Layout

The page function decides the order of its blocks and which of them stand in which column. The engine decides the rest, so that every page looks alike.

| Case | Behaviour |
|---|---|
| Blocks follow one another in the page function. | They are drawn below one another, in that order. |
| Inputs follow one another. | They share a row. Where the window is too narrow, the row breaks. |
| Key figures follow one another. | They share a row in the same way. |
| The page calls blocks inside the columns of a columns block. | The columns stand side by side, each as wide as its share. Inside a column the same rules apply. |
| The window has no room for the columns side by side. | The columns that do not fit move below the others. |
| A column gets no block. | It stays empty and keeps its place. |
| The page calls blocks inside an expander. | They are drawn inside the section while it is open. The page says whether it starts open; after that the user decides. |
| An input stands inside a closed expander. | It keeps its value, and the page function gets that value as from any other input. |
| The page calls tabs. | The row of tabs is drawn where it was called. What a tab shows are the blocks that the function calls after it. |

The columns block returns its columns, and the expander its section. A block that the page function calls inside `with <column>:` or inside `with page.expander(...):` goes there. Each argument of `columns` is a column and gives its share of the width, so `columns(2, 1)` makes the first column twice as wide as the second. Without arguments there are two columns of the same width.

A page cannot set positions, distances or sizes other than the shares of its columns.

## Who sees what

The roles of a page decide who may open it. The data sources decide which records each user gets. Every request checks both again; opening a page grants nothing that lasts.

| Case | Behaviour |
|---|---|
| The user has none of the roles of the page. | The answer is "not found", the same as for a page that does not exist. |
| A request asks for records of a source that the page does not name. | The answer is "not found". |
| The address names a selected record that the source does not deliver to this user. | The table widget returns nothing. The page looks as if nothing were selected. |
| Two users open the same key figure or chart, and the source delivers fewer records to one of them. | Each sees the count, sum or average over their own records. |
| A table widget, a key figure or a chart shows a source that reads a [projection](projections.md) which is not up to date. | It says that the data is being updated. |
| A delegate took over or completed a task in the course. | The course names the delegate and the user they acted for. |
| The course is asked for a workflow instance that the source does not deliver to this user. | Nothing is shown. |
| The course is asked for an instance of a workflow that the source does not declare. | Nothing is shown. |
| The course is asked for a record of a source that names no workflow instance for its records. | The page is not shown. The error names the source. |
| The page function changes the user it receives. | The change is not stored. |
| A form is asked for through a source that does not grant access to task data. | The answer is "not found". The course shows no way to open forms. |
| A form is asked for a task that is not completed, is no user task or belongs to another workflow instance. | The answer is "not found". |
| A form is asked for a workflow instance that the source does not deliver to this user. | The answer is "not found". |
| A field of the form was hidden when it was submitted. | Its value is not shown, and a file in it cannot be fetched. |
| A file is asked for that the form does not show. | The answer is "not found". |
| A follow-up workflow is started for a record that the source does not deliver to this user, or that does not offer it. | The answer is "not found". Nothing is started. |

## Texts and languages

Titles and labels of a page are message ids. The page names a [catalog](../glossary.md#catalog), and the engine shows each text in the language of the user. Without a catalog the texts appear as written.

Records are data and appear as stored. This includes the titles of workflow instances and tasks in the workflow views. A field that holds one of a few codes, such as a status, can give its values labels; tables and charts then show the label in the language of the user. The course is different: the engine translates its task titles with the catalog of the workflow.

## Related

- [ADR 015](../adr/adr_015_overview_pages.md) — why pages are defined by extensions
- [Data sources](data-sources.md) — where the records of a page come from
- [Areas](areas.md) — how a page gets into the menu
- [Workflow views](workflow-views.md) — what a data source can read about workflow instances
- [Projections](projections.md) — tables derived from workflow instances
- [Pages reference](../reference/pages.md) — registration, blocks, address, REST paths
- [Build a page](../guides/extension-developers/build-a-page.md) — step by step
