// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useMemo, useState } from 'react';
import {
  AnalyticalTableSelectionBehavior,
  AnalyticalTableSelectionMode,
  Button,
  ButtonDesign,
  MessageStrip,
  MessageStripDesign,
  Title,
  TitleLevel,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/download';
import { pageSourcePath } from '@/services/ApiService';
import { startRecordWorkflow } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';
import { useSelectUiLoading } from '@/store/ui/selectors';
import { useDispatch } from 'react-redux';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { environment } from '@/environment';
import { useTranslation } from '@/i18n';
import { type DataRowsResponse } from '@/models/dataViewer';
import { type TableBlock } from '@/models/pages';
import { buildDataColumns, recordLinks } from '@/pages/data/buildDataColumns';
import { useRowActions } from '@/pages/data/useRowActions';
import {
  readTableState,
  setPageValue,
  tableQuery,
  type TableState,
  writeTableState,
} from '@/pages/extension-pages/urlState';
import { isBehind, usePagesQuery } from '@/pages/extension-pages/usePagesQuery';
import { type UrlState } from '@/pages/extension-pages/useUrlState';
import { PcAnalyticalTable, PcSearch, type PcTableData } from '@/ui5-components';

interface Props {
  pageName: string;
  block: TableBlock;
  urlState: UrlState;
}

// Rows are known by the key of their record, and the table keeps its selection when
// records arrive: the selection comes from the address, often before the records do.
// The source sorts, so the table leaves the records in the order they arrive in. Left to
// sort by a field it does not show, it would turn them around.
const TABLE_OPTIONS = {
  getRowId: (row: { __key: string }) => row.__key,
  autoResetSelectedRows: false,
  manualSortBy: true,
};

const selectionUrl = (
  path: string,
  params: URLSearchParams,
  key: string,
  value?: string
): string => {
  const next = new URLSearchParams(params);
  setPageValue(next, key, value);
  const query = next.toString();
  return query ? `${path}?${query}` : path;
};

export const TableBlockView: React.FC<Props> = props => {
  const { block, urlState } = props;
  const { pathname } = useLocation();
  const { t } = useTranslation();
  if (block.selectable === 'detail' && block.selected) {
    return (
      <Link to={selectionUrl(pathname, urlState.params, block.key)}>{t('tasks.backToList')}</Link>
    );
  }
  return <RecordsTable {...props} />;
};

const RecordsTable: React.FC<Props> = ({ pageName, block, urlState }) => {
  const { t, language } = useTranslation();
  const dispatch = useDispatch();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const openRecordUrl = (key: string) => selectionUrl(pathname, urlState.params, block.key, key);
  // ID column display: compact by default, toggleable to the full value (header icon).
  const [showFullIds, setShowFullIds] = useState(false);

  const stored = readTableState(urlState.params, block.key);
  // While the user has not chosen an order, the one the page asks for applies.
  const sort = stored.sort ?? block.sort ?? undefined;
  const [sortField, sortDirection] = sort?.split('.') ?? [];
  const sortItem = sortField && sortDirection ? { id: sortField, sortDirection } : undefined;

  const change = (next: (current: TableState) => Partial<TableState>): void => {
    urlState.update(params => {
      const current = readTableState(params, block.key);
      writeTableState(params, block.key, { ...current, ...next(current) });
    });
  };

  const sourcePath = pageSourcePath(pageName, block.source);
  const recordsPath = `${sourcePath}/records`;
  const sourceParams = JSON.stringify(block.params);
  const records = usePagesQuery<DataRowsResponse>(recordsPath, {
    params: sourceParams,
    ...tableQuery({ ...stored, sort }, block.page_size),
  });
  // The export follows the search, the filters and the order of the table, but holds
  // every record that matches, not one page of them.
  const exportUrl = `${environment.apiUrl}${sourcePath}/export.csv?${new URLSearchParams({
    params: sourceParams,
    ...tableQuery({ ...stored, sort }),
  }).toString()}`;

  const fields = records.data?.model.fields ?? [];
  const shown = block.columns
    ? block.columns.flatMap(name => fields.filter(field => field.name === name))
    : fields;
  const tableData: PcTableData = {
    filter: stored.filter,
    sort: sortItem,
    onFilter: (name: string, value?: string) => {
      change(current =>
        (current.filter[name] ?? '') === (value ?? '')
          ? {}
          : { offset: 0, filter: { ...current.filter, [name]: value ?? '' } }
      );
    },
  };
  const rows = useMemo(
    () =>
      (records.data?.ITEMS ?? []).map(item => ({
        ...item.data,
        __key: item.key,
        __actions: item.actions,
      })),
    [records.data]
  );

  // A follow-up workflow of a record: the page starts it and the first task opens.
  const starting = !!useSelectUiLoading(WeDataKey.START_WORKFLOW, 'POST');
  const rowActions = useRowActions(
    rows,
    records.data?.model.has_actions ?? false,
    (row, action) => {
      dispatch(startRecordWorkflow(sourcePath, String(row.__key), action.key, sourceParams));
    },
    starting
  );
  const columns = buildDataColumns(shown, tableData, t, language, {
    // The records of a data model open with their versions and files.
    ...(records.data?.data_model
      ? recordLinks(pageName, pathname, block.source, sourceParams)
      : {}),
    ...(block.selectable &&
      (block.selectable === 'detail' || !records.data?.data_model) && {
        detailLink: row => openRecordUrl(String(row.__key)),
      }),
    showFullIds,
    onToggleIdDisplay: () => {
      setShowFullIds(full => !full);
    },
    actions: rowActions.column,
    // A page places tables into columns of its own, so their columns give way earlier.
    textMinWidth: 120,
  });

  // The marked row follows the address at once. Whether the selection counts is up to
  // the page: it answers with what it makes of it.
  const selectedKey = block.selectable ? urlState.params.get(block.key) : null;
  const selectedRowIds = useMemo(() => (selectedKey ? { [selectedKey]: true } : {}), [selectedKey]);

  return (
    <div>
      {isBehind(records.data) ? (
        <MessageStrip
          design={MessageStripDesign.Information}
          hideCloseButton={true}
          className="mb-4">
          {t('pages.table.behind')}
        </MessageStrip>
      ) : null}
      {block.search || Boolean(block.export) || Boolean(block.title) ? (
        // The title shares a row with the search and the export: the title at its start, they at its end.
        <div className="flex flex-wrap items-center justify-between w-100 mb-4 gap-2">
          {block.title ? <Title level={TitleLevel.H5}>{block.title}</Title> : <span />}
          <div className="flex items-center gap-2">
            {block.search ? (
              <PcSearch
                initialSearch={stored.search}
                searchInput={value => {
                  change(() => ({ offset: 0, search: value ?? '' }));
                }}
              />
            ) : null}
            {block.export ? (
              <Button
                icon="download"
                design={ButtonDesign.Transparent}
                onClick={() => window.open(exportUrl)}>
                {t('data.exportCsv')}
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
      <PcAnalyticalTable
        columns={columns}
        data={rows}
        loading={records.isFetching}
        response={records.isError ? records.error.status || 500 : undefined}
        itemsCount={records.data?.COUNT}
        limit={block.page_size}
        forcePage={Math.floor(stored.offset / block.page_size)}
        pageChange={page => {
          change(() => ({ offset: (page ?? 0) * block.page_size }));
        }}
        filterable={true}
        filter={stored.filter}
        sort={sortItem}
        onSort={event => {
          const { column, sortDirection: direction } = event.detail as {
            column: { id: string };
            sortDirection: string;
          };
          change(() => ({
            offset: 0,
            sort: direction === 'clear' ? undefined : `${column.id}.${direction}`,
          }));
        }}
        selectionMode={
          block.selectable
            ? AnalyticalTableSelectionMode.SingleSelect
            : AnalyticalTableSelectionMode.None
        }
        selectionBehavior={AnalyticalTableSelectionBehavior.RowOnly}
        selectedRowIds={selectedRowIds}
        reactTableOptions={TABLE_OPTIONS}
        onRowClick={event => {
          // The click itself, not the table's own selection state: that state follows
          // the address and must not report back into it.
          const row = event?.detail.row as { original?: { __key?: string } } | undefined;
          const clicked = row?.original?.__key;
          if (!block.selectable || clicked === undefined) return;
          if (event?.target instanceof Element && event.target.closest('a,button,ui5-button'))
            return;
          if (block.selectable === 'detail') {
            navigate(openRecordUrl(clicked));
            return;
          }
          urlState.update(params => {
            setPageValue(
              params,
              block.key,
              params.get(block.key) === clicked ? undefined : clicked
            );
          });
        }}
      />
      {rowActions.dialogs}
    </div>
  );
};
