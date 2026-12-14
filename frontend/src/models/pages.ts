// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// Types mirroring what the Pages BFF answers: a page as a list of blocks.

import { type DataDisplayType, type DataRowsResponse } from '@/models/dataViewer';

export interface SelectBlock {
  type: 'select';
  key: string;
  label: string;
  options: Array<{ value: string; label: string }>;
  // The option in effect.
  value: string;
}

export interface TextBlock {
  type: 'text';
  key: string;
  label: string;
  // The text in effect.
  value: string;
  // A longer text counts as not entered.
  max_length: number;
}

export interface DateBlock {
  type: 'date';
  key: string;
  label: string;
  // The day in effect as year-month-day, if any.
  value: string | null;
}

export interface CheckboxBlock {
  type: 'checkbox';
  key: string;
  label: string;
  // Whether it is on.
  value: boolean;
}

// A row of tabs. The blocks that follow are the content of the tab in effect.
export interface TabsBlock {
  type: 'tabs';
  key: string;
  options: Array<{ value: string; label: string }>;
  // The tab in effect.
  value: string;
}

export interface HeadingBlock {
  type: 'heading';
  text: string;
}

// A text for the reader: a hint or an explanation, shown as plain text.
export interface ParagraphBlock {
  type: 'paragraph';
  text: string;
}

export interface CurrentRecordBlock {
  type: 'current_record';
  source: string;
  record: string;
  params: Record<string, unknown>;
  fields?: string[] | null;
}

export interface TableBlock {
  type: 'table';
  key: string;
  // What stands above the table, if anything.
  title?: string | null;
  source: string;
  // The parameters of the source, sent along with every request for records.
  params: Record<string, unknown>;
  // The fields to show, in this order. Without it: every field of the source.
  columns: string[] | null;
  selectable: boolean | 'detail';
  search: boolean;
  page_size: number;
  // The order while the user has not chosen one, as `<field>.asc` or `<field>.desc`.
  sort: string | null;
  // The key of the selected record, if the source delivers it to the user.
  selected: string | null;
  // Whether the user can download the records as CSV.
  export?: boolean;
}

// What a key figure or a chart asks a data source for.
export interface AggregateRequest {
  source: string;
  params: Record<string, unknown>;
  // count, sum or avg
  measure: string;
  // The field a sum or an average measures.
  field: string | null;
}

// One number over the records of a source.
export interface KeyFigureBlock extends AggregateRequest {
  type: 'key_figure';
  label: string;
}

// One value per group of records of a source.
export interface ChartBlock extends AggregateRequest {
  type: 'chart';
  title: string | null;
  kind: 'bar' | 'line';
  // The field whose values form the groups.
  group_by: string;
  // day, week, month or year, if the groups are spans of time.
  bucket: string | null;
}

export interface AggregateGroup {
  // A value of the group field, or the name of a time bucket such as 2026-03.
  group: unknown;
  value: number | null;
}

export interface AggregateResponse {
  // One entry per group; without grouping a single entry for all records.
  groups: AggregateGroup[];
  // Whether the source has more groups than these.
  more: boolean;
  // How a value is shown: as the measured field is, or as a plain number for a count.
  value_type: DataDisplayType;
  value_format: string | null;
  // How a group is shown, unless it is a time bucket.
  group_type: DataDisplayType | null;
  // The labels of the groups, where the group field declares labels for its values.
  group_values?: Record<string, string> | null;
  // The projections the source reads, each with how current it is, as with its records.
  projections?: DataRowsResponse['projections'];
}

// Blocks side by side: the blocks of each column, from left to right.
export interface ColumnsBlock {
  type: 'columns';
  columns: Array<Array<PageBlock | UnknownBlock>>;
  // How wide each column is against the others.
  widths: number[];
}

// A section the user opens and closes, with the blocks inside it.
export interface ExpanderBlock {
  type: 'expander';
  label: string;
  // Whether the section is open when the page is first shown.
  expanded: boolean;
  blocks: Array<PageBlock | UnknownBlock>;
}

// Where the read-only form of a completed user task is fetched.
export interface TaskFormReference {
  source: string;
  params: Record<string, unknown>;
  instance: string;
  task: string;
}

export interface TimelineEntry {
  title: string;
  subtitle: string | null;
  person: string | null;
  // For whom the person acted, if as a delegate.
  on_behalf_of?: string | null;
  // ready, completed, error or cancelled
  state: string | null;
  at: string | null;
  until: string | null;
  // The form that was submitted here, if the user may open it.
  form?: TaskFormReference | null;
}

export interface TimelineBlock {
  type: 'timeline';
  title: string | null;
  items: TimelineEntry[];
  // What stands in place of the items while there are none.
  empty?: string | null;
}

export interface TaskFormBlock {
  type: 'task_form';
  title: string | null;
  form: TaskFormReference;
}

// A button that starts a workflow and opens its first task.
export interface StartWorkflowBlock {
  type: 'start_workflow';
  workflow: string;
  label: string;
}

// A completed form: its schemas, made read-only, and what was submitted.
export interface TaskFormResponse {
  task_id: string;
  title: string;
  jsonschema: Record<string, unknown>;
  uischema: Record<string, unknown>;
  data: Record<string, unknown>;
}

// A block of a type this bundle does not know yet. It is shown as a placeholder.
export interface UnknownBlock {
  type: string;
}

export type PageBlock =
  | SelectBlock
  | TextBlock
  | DateBlock
  | CheckboxBlock
  | TabsBlock
  | HeadingBlock
  | ParagraphBlock
  | TableBlock
  | CurrentRecordBlock
  | KeyFigureBlock
  | ChartBlock
  | TimelineBlock
  | TaskFormBlock
  | StartWorkflowBlock
  | ColumnsBlock
  | ExpanderBlock;

export interface PageResponse {
  name: string;
  title: string;
  blocks: Array<PageBlock | UnknownBlock>;
  // The zone in which date inputs and charts over time count days.
  time_zone: string;
}

export interface AreaEntry {
  kind: 'page' | 'workflow_start';
  // The name of the page or workflow.
  target: string;
  label: string;
}

// An area of the menu with the entries the user may use.
export interface Area {
  id: string;
  // When omitted, the area ID is its label.
  label: string | null;
  entries: AreaEntry[];
  // The workflows the area is about: those it starts, and those its pages show.
  workflows?: string[];
}
