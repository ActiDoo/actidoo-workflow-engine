// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// One projection (ADR 015): the workflow instances for which it gave up, with the way
// to try them again or to have everything built anew, and the history of its attempts.

import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useDispatch, useSelector } from 'react-redux';
import { useParams } from 'react-router-dom';
import {
  AnalyticalTableColumnDefinition,
  Button,
  ButtonDesign,
  Dialog,
  Label,
  Link,
  TextAlign,
  Title,
  TitleLevel,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/refresh';
import '@ui5/webcomponents-icons/dist/synchronize';

import { State } from '@/store';
import { WeDataKey } from '@/store/generic-data/setup';
import { getRequest, postRequest, resetStateForKey } from '@/store/generic-data/actions';
import { addToast } from '@/store/ui/actions';
import { useSelectUiLoading } from '@/store/ui/selectors';
import {
  PcAnalyticalTable,
  PcDateColumn,
  PcDynamicPage,
  PcInputColumn,
  type PcTableData,
} from '@/ui5-components';
import {
  type AdditionalTableData,
  useAdditionalTableFunctions,
} from '@/ui5-components/hooks/useAdditionalTableFunctions';
import {
  calculateInitialPage,
  getQueryParamsFromTableData,
} from '@/ui5-components/services/PageService';
import { fetchPost } from '@/ui5-components/services/FetchService';
import { WeToastContent } from '@/utils/components/WeToast';
import { environment } from '@/environment';
import { useTranslation } from '@/i18n';
import { type ProjectionRun } from '@/models/models';
import { statusText } from '@/pages/admin/projections/projectionStatus';

type Translate = ReturnType<typeof useTranslation>['t'];

// The workflow instance of a row leads to its page in the administration.
const INSTANCE_LINK = {
  pre: '/admin/all-workflows/',
  parts: [{ value: 'workflow_instance_id', isInstanceValue: true }],
};

const AdminProjectionDetails: React.FC = () => {
  // Remount per projection: the table-state hook is not resettable.
  const { projectionName = '' } = useParams<{ projectionName: string }>();
  return <AdminProjectionDetailsInner key={projectionName} projectionName={projectionName} />;
};

const AdminProjectionDetailsInner: React.FC<{ projectionName: string }> = ({ projectionName }) => {
  const { t } = useTranslation();
  const dispatch = useDispatch();
  const overviewKey = WeDataKey.ADMIN_GET_PROJECTIONS;
  const failuresKey = WeDataKey.ADMIN_GET_PROJECTION_FAILURES;
  const runsKey = WeDataKey.ADMIN_GET_PROJECTION_RUNS;

  const overview = useSelector((state: State) => state.data[overviewKey]);
  const failures = useSelector((state: State) => state.data[failuresKey]);
  const runs = useSelector((state: State) => state.data[runsKey]);
  const failuresLoading = useSelectUiLoading(failuresKey, 'POST');
  const runsLoading = useSelectUiLoading(runsKey, 'POST');
  const failuresFailed = (failures?.postResponse ?? 200) !== 200;

  const [failureTable] = useAdditionalTableFunctions(environment.tableCount);
  const [runTable] = useAdditionalTableFunctions(environment.tableCount);
  // Counts up to load everything again: after an action, or when asked to.
  const [reloads, setReloads] = useState(0);
  const [working, setWorking] = useState(false);
  const [confirmRebuild, setConfirmRebuild] = useState(false);
  // The run whose detail is open.
  const [opened, setOpened] = useState<ProjectionRun | null>(null);

  const projection =
    (overview?.data?.projections ?? []).find(known => known.name === projectionName) ?? null;
  const overviewLoaded = overview?.data !== undefined;

  useEffect(() => {
    // What is shown stays while it is asked for again.
    dispatch(getRequest(overviewKey, { keepData: true }));
  }, [reloads]);

  // The table keys are shared by all projections: drop what another one left behind.
  useEffect(() => {
    dispatch(resetStateForKey(failuresKey));
    dispatch(resetStateForKey(runsKey));
  }, [projectionName]);

  const loadTable = (key: WeDataKey, table: AdditionalTableData): void => {
    dispatch(
      postRequest(key, {}, undefined, {
        ...getQueryParamsFromTableData(table, environment.tableCount),
        projection: projectionName,
        keepData: true,
      })
    );
  };
  useEffect(() => {
    if (projection !== null) loadTable(failuresKey, failureTable);
  }, [failureTable.loadData, reloads, projection === null]);
  useEffect(() => {
    if (projection !== null) loadTable(runsKey, runTable);
  }, [runTable.loadData, reloads, projection === null]);

  // An action of the operator: say what came of it, then show the new state.
  const act = (path: string, body: object, done: (answer: any) => string): void => {
    setWorking(true);
    fetchPost(`${environment.apiUrl}admin/${path}`, body)
      .then(result => {
        if (result.response !== 200) throw new Error(String(result.response));
        dispatch(addToast(<WeToastContent type="success" text={done(result.data)} />));
        setReloads(count => count + 1);
      })
      .catch(() => {
        dispatch(addToast(<WeToastContent type="error" text={t('projections.actionError')} />));
      })
      .finally(() => {
        setWorking(false);
      });
  };
  const retry = (instanceId?: string): void => {
    act(
      'retry_projection',
      { projection: projectionName, ...(instanceId ? { workflow_instance_id: instanceId } : {}) },
      answer => t('projections.retried', { count: answer.retried })
    );
  };
  const rebuild = (): void => {
    setConfirmRebuild(false);
    act('rebuild_projection', { projection: projectionName }, answer =>
      t(answer.started ? 'projections.rebuildStarted' : 'projections.rebuildRunning')
    );
  };

  return (
    <PcDynamicPage
      header={{
        title: projectionName,
        showBack: true,
        forceBackTo: '/admin/projections',
        actionSection: (
          <div className="flex gap-2">
            <Button
              icon="refresh"
              design={ButtonDesign.Transparent}
              onClick={() => {
                setReloads(count => count + 1);
              }}>
              {t('projections.refresh')}
            </Button>
            <Button
              icon="synchronize"
              design={ButtonDesign.Transparent}
              disabled={working || projection === null}
              onClick={() => {
                setConfirmRebuild(true);
              }}>
              {t('projections.rebuild')}
            </Button>
          </div>
        ),
      }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
      {overviewLoaded && projection === null ? (
        <Label>{t('projections.notFound')}</Label>
      ) : (
        <>
          {projection !== null ? (
            <div className="mb-4">
              <Label wrappingType="Normal">
                {[
                  `${t('projections.workflow')}: ${projection.workflow}`,
                  `${t('projections.revision')}: ${projection.revision ?? '–'}`,
                  `${t('projections.state')}: ${statusText(projection, t)}`,
                  `${t('projections.pending')}: ${projection.pending}`,
                  `${t('projections.failed')}: ${projection.failed}`,
                ].join(' · ')}
              </Label>
            </div>
          ) : null}

          <div className="flex items-center justify-between w-100 mb-4 gap-2">
            <Title level={TitleLevel.H5}>{t('projections.failures')}</Title>
            <Button
              disabled={working || !projection?.failed}
              onClick={() => {
                retry();
              }}>
              {t('projections.retryAll')}
            </Button>
          </div>
          <PcAnalyticalTable
            columns={failureColumns(failureTable, t, working, retry)}
            initialPage={calculateInitialPage(failureTable.offset, environment.tableCount)}
            data={failures?.data?.ITEMS ?? []}
            loading={failuresLoading}
            response={failures?.postResponse}
            pageChange={failureTable.onPageClick}
            filter={failureTable.filter}
            sort={failureTable.sort}
            onSort={failureTable.onSort}
            itemsCount={failures?.data?.COUNT}
            limit={environment.tableCount}
            forcePage={failureTable.forcePage}
            filterable={true}
            // Only an answer can say that nothing failed.
            noDataText={failuresFailed ? undefined : t('projections.noFailures')}
          />

          <Title level={TitleLevel.H5} className="mt-6 mb-2">
            {t('projections.runs')}
          </Title>
          <div className="mb-4">
            <Label wrappingType="Normal">{t('projections.runsNote')}</Label>
          </div>
          <PcAnalyticalTable
            columns={runColumns(runTable, t, setOpened)}
            initialPage={calculateInitialPage(runTable.offset, environment.tableCount)}
            data={runs?.data?.ITEMS ?? []}
            loading={runsLoading}
            response={runs?.postResponse}
            pageChange={runTable.onPageClick}
            filter={runTable.filter}
            sort={runTable.sort}
            onSort={runTable.onSort}
            itemsCount={runs?.data?.COUNT}
            limit={environment.tableCount}
            forcePage={runTable.forcePage}
            filterable={true}
          />
        </>
      )}
      {createPortal(
        <>
          <Dialog
            open={confirmRebuild}
            headerText={t('projections.rebuild')}
            // UI5 closes itself on ESC; sync the React state or reopening is a no-op.
            onAfterClose={() => {
              setConfirmRebuild(false);
            }}
            footer={
              <div className="w-full flex justify-end gap-2 mt-2">
                <Button design={ButtonDesign.Emphasized} onClick={rebuild}>
                  {t('projections.rebuild')}
                </Button>
                <Button
                  onClick={() => {
                    setConfirmRebuild(false);
                  }}>
                  {t('common.actions.cancel')}
                </Button>
              </div>
            }>
            <div className="p-2 max-w-md">{t('projections.rebuildConfirm')}</div>
          </Dialog>
          <Dialog
            open={opened !== null}
            headerText={t('projections.detail')}
            onAfterClose={() => {
              setOpened(null);
            }}
            footer={
              <div className="w-full flex justify-end mt-2">
                <Button
                  onClick={() => {
                    setOpened(null);
                  }}>
                  {t('common.actions.close')}
                </Button>
              </div>
            }>
            <pre className="p-2 max-w-4xl whitespace-pre-wrap text-xs">{opened?.detail}</pre>
          </Dialog>
        </>,
        document.body
      )}
    </PcDynamicPage>
  );
};

const failureColumns = (
  table: PcTableData,
  t: Translate,
  working: boolean,
  retry: (instanceId: string) => void
): AnalyticalTableColumnDefinition[] => [
  {
    ...PcInputColumn(
      'workflow_instance_id',
      t('projections.instance'),
      table,
      undefined,
      INSTANCE_LINK
    ),
    disableSortBy: true,
  },
  {
    Header: t('projections.attempts'),
    accessor: 'attempts',
    hAlign: TextAlign.End,
    width: 110,
    disableFilters: true,
  },
  { ...PcDateColumn('last_attempt_at', t('projections.lastAttempt'), table), disableFilters: true },
  { ...PcInputColumn('error', t('projections.error'), table), disableSortBy: true },
  {
    accessor: '.',
    disableFilters: true,
    disableSortBy: true,
    width: 130,
    hAlign: TextAlign.Center,
    Cell: (instance: any) => (
      <Button
        disabled={working}
        onClick={() => {
          retry(instance.row.original.workflow_instance_id);
        }}>
        {t('projections.retry')}
      </Button>
    ),
  },
];

const runColumns = (
  table: PcTableData,
  t: Translate,
  open: (run: ProjectionRun) => void
): AnalyticalTableColumnDefinition[] => [
  { ...PcDateColumn('finished_at', t('projections.finishedAt'), table), disableFilters: true },
  {
    ...PcInputColumn('outcome', t('projections.outcome'), table),
    disableSortBy: true,
    Cell: ({ value }: { value: string }) => t(`projections.outcomes.${value}`, value),
  },
  {
    ...PcInputColumn(
      'workflow_instance_id',
      t('projections.instance'),
      table,
      undefined,
      INSTANCE_LINK
    ),
    disableSortBy: true,
  },
  {
    Header: t('projections.workflowRevision'),
    accessor: 'workflow_revision',
    hAlign: TextAlign.End,
    disableFilters: true,
    disableSortBy: true,
  },
  {
    Header: t('projections.duration'),
    accessor: 'duration_ms',
    hAlign: TextAlign.End,
    disableFilters: true,
    Cell: ({ value }: { value: number }) => `${value} ms`,
  },
  {
    Header: t('projections.rows'),
    accessor: 'row_count',
    hAlign: TextAlign.End,
    disableFilters: true,
    disableSortBy: true,
  },
  {
    Header: t('projections.detail'),
    accessor: 'detail',
    disableFilters: true,
    disableSortBy: true,
    Cell: (instance: any) =>
      instance.row.original.detail ? (
        <Link
          onClick={() => {
            open(instance.row.original);
          }}>
          {t('projections.showDetail')}
        </Link>
      ) : null,
  },
];

export default AdminProjectionDetails;
