// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// Types mirroring the backend workflow-data API (DataModelSchema / ListRowsResponse).

export type DataDisplayType =
  | 'string'
  | 'number'
  | 'decimal'
  | 'boolean'
  | 'datetime'
  | 'date'
  | 'file';

export interface DataFileRef {
  id?: string | null;
  hash?: string | null;
  filename?: string | null;
  mimetype?: string | null;
}

export interface DataFieldSchema {
  name: string;
  label: string;
  type: DataDisplayType;
  format?: string | null;
  // The labels of the values the field can hold. A value without one is shown as it is.
  values?: Record<string, string> | null;
  nullable: boolean;
  primary_key: boolean;
  virtual: boolean;
  sortable: boolean;
  filterable: boolean;
}

export interface DataActionSchema {
  key: string;
  label: string;
  target: string;
}

export interface DataModelSchema {
  name: string;
  // Human-readable model label (falls back to ``name`` when not declared).
  label?: string | null;
  fields: DataFieldSchema[];
  // Number of rows the current user may see. Only set in the catalog (list_models).
  row_count?: number | null;
  // Whether the model declares follow-up actions — stable per model.
  has_actions?: boolean | null;
}

export interface DataRow {
  // Identifies the record: the id of a data-model row, the declared key of a data source.
  key: string;
  data: Record<string, unknown>;
  actions: DataActionSchema[];
}

export interface DataRowsResponse {
  ITEMS: DataRow[];
  COUNT: number;
  model: DataModelSchema;
  // Present on a page's model-backed source, for record history and file links.
  data_model?: string | null;
  // The projections a data source reads, each with how current it is: rebuilding,
  // updating or up_to_date. Not set for the rows of a data model.
  projections?: Array<{ name: string; status: string }>;
}

// One version of a record on the detail page (data + metadata independent of the
// declared fields).
export interface DataVersionEntry {
  data: Record<string, unknown>;
  created_at: string | null;
  action: string | null;
}

export interface DataVersionChainResponse {
  versions: DataVersionEntry[];
  model: DataModelSchema;
  // Follow-up workflows available on the current (head) version for this user.
  actions: DataActionSchema[];
}
