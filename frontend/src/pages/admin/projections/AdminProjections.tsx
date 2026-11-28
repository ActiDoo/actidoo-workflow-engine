// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// The projections (ADR 015) as an administrator sees them: one row each with what is
// waiting and what failed. The arrow opens the failures and the history of a projection.

import React, { useEffect } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import {
  AnalyticalTableColumnDefinition,
  Button,
  ButtonDesign,
  Label,
  TextAlign,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/refresh';

import { State } from '@/store';
import { WeDataKey } from '@/store/generic-data/setup';
import { getRequest } from '@/store/generic-data/actions';
import { useSelectUiLoading } from '@/store/ui/selectors';
import { PcAnalyticalTable, PcArrowLink, PcDynamicPage } from '@/ui5-components';
import { PcDateString } from '@/ui5-components/utils/PcDateString';
import { useTranslation } from '@/i18n';
import { statusText } from '@/pages/admin/projections/projectionStatus';

const AdminProjections: React.FC = () => {
  const { t } = useTranslation();
  const dispatch = useDispatch();
  const key = WeDataKey.ADMIN_GET_PROJECTIONS;
  const data = useSelector((state: State) => state.data[key]);
  const loading = useSelectUiLoading(key);

  const load = (): void => {
    dispatch(getRequest(key, {}));
  };
  useEffect(load, [dispatch, key]);

  const rows = (data?.data?.projections ?? []).map(projection => ({
    ...projection,
    state: statusText(projection, t),
  }));
  const date = ({ value }: { value?: string | null }): JSX.Element => (
    <PcDateString val={value ?? undefined} />
  );

  const columns: AnalyticalTableColumnDefinition[] = [
    { Header: t('projections.projection'), accessor: 'name' },
    { Header: t('projections.workflow'), accessor: 'workflow' },
    { Header: t('projections.revision'), accessor: 'revision', hAlign: TextAlign.End, width: 110 },
    { Header: t('projections.state'), accessor: 'state' },
    { Header: t('projections.pending'), accessor: 'pending', hAlign: TextAlign.End, width: 110 },
    { Header: t('projections.oldestPending'), accessor: 'oldest_pending_since', Cell: date },
    { Header: t('projections.failed'), accessor: 'failed', hAlign: TextAlign.End, width: 130 },
    { Header: t('projections.lastSuccess'), accessor: 'last_success_at', Cell: date },
    {
      accessor: '.',
      disableFilters: true,
      disableSortBy: true,
      width: 70,
      hAlign: TextAlign.Center,
      Cell: (instance: any) => (
        <PcArrowLink link={encodeURIComponent(instance.row.original.name)} />
      ),
    },
  ];

  return (
    <PcDynamicPage
      header={{
        title: t('projections.title'),
        actionSection: (
          <Button icon="refresh" design={ButtonDesign.Transparent} onClick={load}>
            {t('projections.refresh')}
          </Button>
        ),
      }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
      <Label className="mb-2">{t('projections.intro')}</Label>
      <PcAnalyticalTable
        columns={columns}
        data={rows}
        loading={!!loading || data?.response === undefined}
        response={data?.response}
        noDataText={t('projections.noProjections')}
      />
    </PcDynamicPage>
  );
};

export default AdminProjections;
