// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React from 'react';
import {
  AnalyticalTableColumnDefinition,
  Button,
  ButtonDesign,
  Icon,
  InputType,
  Option,
  Select,
  TextAlign,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/resize-horizontal';
import '@ui5/webcomponents-icons/dist/overflow';
import { PcDateColumn, PcInputColumn, PcTableData } from '@/ui5-components';
import { PcArrowLink } from '@/ui5-components/utils/PcArrowLink';
import { DataActionSchema, DataFieldSchema, DataFileRef } from '@/models/dataViewer';
import { type useTranslation } from '@/i18n';
import { formatFieldValue } from '@/pages/data/formatFieldValue';
import { recordApiPath, recordFileUrl } from '@/services/ApiService';

type Translate = ReturnType<typeof useTranslation>['t'];
type Row = Record<string, unknown>;

interface ActionsColumn {
  onAction: (row: Row, action: DataActionSchema) => void;
  // Row actions either fit inline or are collapsed into a per-row menu; the
  // decision is made once for the whole column so all rows look alike.
  asMenu: boolean;
  onOpenMenu: (row: Row, openerId: string) => void;
  width: number;
}

export interface DataColumnOptions {
  // ID column display: compact (8 chars + ellipsis) by default, toggleable to the
  // full value via the icon in the column header (for copying/searching).
  showFullIds: boolean;
  onToggleIdDisplay: () => void;
  // Where a file of a row is downloaded. Without it, files show their name only.
  fileUrl?: (row: Row, ref: DataFileRef) => string;
  // Adds a trailing arrow that opens this link.
  detailLink?: (row: Row) => string;
  // Adds a column with the actions each row carries in ``__actions``.
  actions?: ActionsColumn;
  // How narrow a text column may get before the table scrolls sideways. Default 150.
  textMinWidth?: number;
}

// The links of a record of a data model: its files, and the view that opens it with
// its versions. `params` are the parameters of the source as JSON.
export const recordLinks = (
  pageName: string,
  pagePath: string,
  source: string,
  params: string
): Pick<DataColumnOptions, 'fileUrl' | 'detailLink'> => {
  const detailPath = `${pagePath.replace(/\/$/, '')}/records/${encodeURIComponent(source)}`;
  const query = params === '{}' ? '' : `?params=${encodeURIComponent(params)}`;
  return {
    fileUrl: (row, ref) =>
      recordFileUrl(
        recordApiPath(pageName, source, String(row.__key)),
        row.version,
        ref.hash,
        params
      ),
    detailLink: row => `${detailPath}/${encodeURIComponent(String(row.__key))}${query}`,
  };
};

const booleanFilter = (
  tableData: PcTableData,
  columnId: string,
  t: Translate
): React.ReactElement => (
  <Select
    className="w-full"
    onChange={e => {
      tableData.onFilter(columnId, e.detail.selectedOption?.dataset?.value ?? '');
    }}>
    <Option data-value="">{t('data.filter.all')}</Option>
    <Option data-value="true">{t('data.yes')}</Option>
    <Option data-value="false">{t('data.no')}</Option>
  </Select>
);

// A field that names its values is filtered by picking one of them.
const valuesFilter = (
  tableData: PcTableData,
  columnId: string,
  values: Record<string, string>,
  t: Translate
): React.ReactElement => (
  <Select
    className="w-full"
    onChange={e => {
      tableData.onFilter(columnId, e.detail.selectedOption?.dataset?.value ?? '');
    }}>
    <Option data-value="">{t('data.filter.all')}</Option>
    {Object.entries(values).map(([value, label]) => (
      <Option key={value} data-value={value} selected={tableData.filter[columnId] === value}>
        {label}
      </Option>
    ))}
  </Select>
);

// Render a cell value through the shared formatter.
const cell = (
  field: DataFieldSchema,
  language: string,
  t: Translate,
  fileUrl: DataColumnOptions['fileUrl']
) =>
  function FormattedCell(instance: any): React.ReactNode {
    const row = instance.row.original;
    return (
      <>
        {formatFieldValue(field, row[field.name], {
          language,
          t,
          fileUrl: fileUrl && (ref => fileUrl(row, ref)),
        })}
      </>
    );
  };

// A text is cut with an ellipsis where its column ends, and shows in full as a tooltip.
// The cell of the table is a flex container, which cuts its text without either.
const textCell = (field: DataFieldSchema, language: string, t: Translate) =>
  function TruncatedTextCell(instance: any): React.ReactNode {
    const text = formatFieldValue(field, instance.row.original[field.name], { language, t });
    return typeof text === 'string' ? (
      <span className="truncate min-w-0" title={text}>
        {text}
      </span>
    ) : null;
  };

const fieldColumn = (
  field: DataFieldSchema,
  tableData: PcTableData,
  t: Translate,
  ctx: DataColumnOptions,
  language: string
): AnalyticalTableColumnDefinition => {
  const formatted = cell(field, language, t, ctx.fileUrl);
  const common = {
    disableSortBy: !field.sortable,
    disableFilters: !field.filterable,
  };

  // Compact id column: a full UUID has no scan value — show a monospaced short
  // form with a trailing ellipsis; the icon in the header switches to the full,
  // copyable value. (Only string PKs — the numeric ``version`` PK part stays a
  // plain number column.)
  if (field.primary_key && (field.type === 'string' || !field.type)) {
    const base = PcInputColumn(field.name, field.label, tableData);
    const full = ctx.showFullIds;
    return {
      ...base,
      ...common,
      width: full ? 330 : 130,
      Header: (data: any) => (
        <div className="flex items-center justify-between w-full min-w-0 gap-1">
          <span className="truncate">
            {typeof base.Header === 'function' ? (base.Header as any)(data) : <>{field.label}</>}
          </span>
          <span
            className="flex items-center shrink-0 cursor-pointer"
            onClick={(e: React.MouseEvent) => {
              e.stopPropagation(); // don't trigger the column's sort/filter popover
              ctx.onToggleIdDisplay();
            }}>
            <Icon
              name="resize-horizontal"
              accessibleName={t(full ? 'data.shortenIds' : 'data.showFullIds')}
              showTooltip
              className="w-4 h-4 text-brand-primary hover:text-brand-primary-strong"
            />
          </span>
        </div>
      ),
      Cell: (instance: any) => {
        const value = String(instance.row.original[field.name] ?? '');
        const truncated = !full && value.length > 8;
        return (
          <span className="font-mono" title={value}>
            {truncated ? `${value.slice(0, 8)}…` : value}
          </span>
        );
      },
    };
  }

  switch (field.type) {
    case 'datetime':
      // Cell override: PcDateColumn's default cell formats without a locale —
      // route the value through the shared, locale-aware formatter instead.
      // Filter and sortType from the spread stay intact.
      return {
        ...PcDateColumn(field.name, field.label, tableData),
        ...common,
        minWidth: 170,
        Cell: formatted,
      };
    case 'date':
      return {
        ...PcDateColumn(field.name, field.label, tableData),
        ...common,
        minWidth: 130,
        Cell: formatted,
      };
    case 'number':
    case 'decimal':
      // Honor the field-schema ``format`` hint (e.g. ``currency:EUR``) for display,
      // while the underlying value stays numeric for server-side sort/filter.
      return {
        ...PcInputColumn(field.name, field.label, tableData, InputType.Number),
        ...common,
        minWidth: 120,
        hAlign: TextAlign.End,
        Cell: formatted,
      };
    case 'boolean':
      return {
        ...PcInputColumn(field.name, field.label, tableData),
        ...common,
        minWidth: 110,
        hAlign: TextAlign.Center,
        Cell: formatted,
        Filter: field.filterable ? (d: any) => booleanFilter(tableData, d.column.id, t) : undefined,
      };
    case 'file':
      return {
        ...PcInputColumn(field.name, field.label, tableData),
        ...common,
        minWidth: 180,
        Cell: formatted,
      };
    default:
      return {
        ...PcInputColumn(field.name, field.label, tableData),
        ...common,
        minWidth: ctx.textMinWidth ?? 150,
        Cell: textCell(field, language, t),
        ...(field.values && field.filterable
          ? { Filter: (d: any) => valuesFilter(tableData, d.column.id, field.values ?? {}, t) }
          : {}),
      };
  }
};

const actionsColumn = (t: Translate, ctx: ActionsColumn): AnalyticalTableColumnDefinition => ({
  accessor: '__actions',
  Header: () => <>{t('data.actions')}</>,
  disableFilters: true,
  disableSortBy: true,
  width: ctx.width,
  Cell: (instance: any) => {
    const row = instance.row.original;
    const actions = (row.__actions ?? []) as DataActionSchema[];
    if (actions.length === 0) return null;
    // Table rows have a fixed height: buttons must never wrap, or they spill
    // over the neighbouring rows. Long or many labels go into a menu instead.
    if (ctx.asMenu) {
      const openerId = `data-actions-opener-${String(instance.row.id)}`;
      // Icon only: the column header already says "actions", and the narrow
      // trigger leaves the width to the data columns.
      return (
        <Button
          id={openerId}
          icon="overflow"
          design={ButtonDesign.Transparent}
          accessibleName={t('data.actions')}
          title={t('data.actions')}
          onClick={() => {
            ctx.onOpenMenu(row, openerId);
          }}
        />
      );
    }
    return (
      <div className="flex items-center gap-2 w-full min-w-0 overflow-hidden">
        {actions.map(action => (
          <Button
            key={action.key}
            className="min-w-0"
            title={action.label}
            design={ButtonDesign.Transparent}
            onClick={() => {
              ctx.onAction(row, action);
            }}>
            {action.label}
          </Button>
        ))}
      </div>
    );
  },
});

// Trailing arrow opening the record's detail page.
const detailColumn = (link: (row: Row) => string): AnalyticalTableColumnDefinition => ({
  accessor: '__detail',
  Header: () => null,
  disableFilters: true,
  disableSortBy: true,
  width: 60,
  hAlign: TextAlign.Center,
  Cell: (instance: any) => <PcArrowLink link={link(instance.row.original)} />,
});

export const buildDataColumns = (
  fields: DataFieldSchema[],
  tableData: PcTableData,
  t: Translate,
  language: string,
  options: DataColumnOptions
): AnalyticalTableColumnDefinition[] => {
  const columns = fields.map(field => fieldColumn(field, tableData, t, options, language));
  if (options.actions) columns.push(actionsColumn(t, options.actions));
  if (options.detailLink) columns.push(detailColumn(options.detailLink));
  return columns;
};
