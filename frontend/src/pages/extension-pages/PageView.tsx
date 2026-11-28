// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { useParams } from 'react-router-dom';
import { Loader, Text } from '@ui5/webcomponents-react';
import { useTranslation } from '@/i18n';
import { type PageBlock, type PageResponse, type UnknownBlock } from '@/models/pages';
import { BlockList } from '@/pages/extension-pages/BlockList';
import { pageValues } from '@/pages/extension-pages/urlState';
import { usePagesQuery } from '@/pages/extension-pages/usePagesQuery';
import { useUrlState } from '@/pages/extension-pages/useUrlState';
import { PcDynamicPage } from '@/ui5-components';

/** Whether a block counts days: a date input, or a chart over time, also inside columns and sections. */
const countsDays = (blocks: Array<PageBlock | UnknownBlock>): boolean =>
  blocks.some(block => {
    const known = block as PageBlock;
    switch (known.type) {
      case 'date':
        return true;
      case 'chart':
        return known.bucket !== null;
      case 'columns':
        return known.columns.some(countsDays);
      case 'expander':
        return countsDays(known.blocks);
      default:
        return false;
    }
  });

/** A page that an extension defined. The backend describes it as blocks; this renders them. */
const PageView: React.FC = () => {
  const { pageName = '' } = useParams<{ pageName: string }>();
  // Remount per page, so no state of one page lingers on the next.
  return <PageViewInner key={pageName} pageName={pageName} />;
};

const PageViewInner: React.FC<{ pageName: string }> = ({ pageName }) => {
  const { t } = useTranslation();
  const urlState = useUrlState();
  // Only inputs and selections render the page again; a table paging on does not.
  const page = usePagesQuery<PageResponse>(
    [pageName],
    `user/pages/${encodeURIComponent(pageName)}`,
    pageValues(urlState.params)
  );

  const error = page.isError
    ? t(page.error.status === 404 ? 'pages.notFound' : 'pages.loadingError')
    : undefined;

  return (
    <PcDynamicPage
      header={{ title: page.data?.title ?? '', error }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
      <Loader className={page.isFetching ? '' : 'opacity-0'} />
      {page.data && !page.isError ? (
        <div className="pt-2">
          <BlockList pageName={pageName} blocks={page.data.blocks} urlState={urlState} />
          {countsDays(page.data.blocks) ? (
            <Text className="block pt-4 text-xs text-text-subtle">
              {t('pages.timeZone', { zone: page.data.time_zone })}
            </Text>
          ) : null}
        </div>
      ) : null}
    </PcDynamicPage>
  );
};

export default PageView;
