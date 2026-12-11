// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { Icon, Input, Text } from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/search';
import { useTranslation } from '@/i18n';
import { useAreas } from '@/pages/areas/useAreas';
import { PcDynamicPage } from '@/ui5-components';

/** The areas the menu offers the user, as tiles. */
const AreasOverview: React.FC = () => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const areas = useAreas();
  const [search, setSearch] = useState('');

  // One area needs no overview.
  if (areas.data?.length === 1) return <Navigate to={`/areas/${areas.data[0].id}`} replace />;

  const wanted = search.trim().toLowerCase();
  const shown = (areas.data ?? [])
    .map(area => ({ ...area, name: area.label ?? area.id }))
    .filter(
      area =>
        !wanted ||
        area.name.toLowerCase().includes(wanted) ||
        area.entries.some(entry => entry.label.toLowerCase().includes(wanted))
    );

  return (
    <PcDynamicPage
      header={{
        title: t('navigation.areas'),
        error: areas.isError ? t('pages.loadingError') : undefined,
      }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
      <div className="flex justify-end mb-4 pt-2">
        <Input
          icon={<Icon name="search" />}
          accessibleName={t('common.actions.search')}
          placeholder={t('common.actions.search')}
          value={search}
          onInput={event => {
            setSearch(event.target.value ?? '');
          }}
        />
      </div>
      {areas.data && shown.length === 0 ? <Text>{t('areas.empty')}</Text> : null}
      <div className="grid gap-4 grid-cols-1 md:grid-cols-2 xl:grid-cols-3">
        {shown.map(area => {
          const entries = area.entries
            .map(entry => entry.label)
            .filter(label => label !== area.name);
          return (
            // Flat like the other tiles of the application: a thin border, no shadow.
            // Under the pointer and when pressed it takes the tile colours of the Fiori theme.
            <button
              key={area.id}
              type="button"
              className="pc-tile rounded border border-solid border-border-subtle bg-neutral-0 p-4 text-left focus-visible:border-brand-primary"
              onClick={() => {
                navigate(`/areas/${area.id}`);
              }}>
              {/* Plain text: a title element of the library keeps its own text cursor. */}
              <span className="block text-base font-bold text-text-default">{area.name}</span>
              {entries.length > 0 && (
                <p className="mt-1 mb-0 text-sm text-text-subtle">{entries.join(' · ')}</p>
              )}
            </button>
          );
        })}
      </div>
    </PcDynamicPage>
  );
};

export default AreasOverview;
