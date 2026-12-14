// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { useTranslation } from '@/i18n';
import { type KeyFigureBlock } from '@/models/pages';
import { useAggregate } from '@/pages/extension-pages/useAggregate';
import { isBehind } from '@/pages/extension-pages/usePagesQuery';
import { formatDataNumber } from '@/utils/format/formatNumber';

/** One number over the records of a data source, with what it counts above it. */
export const KeyFigureBlockView: React.FC<{ pageName: string; block: KeyFigureBlock }> = ({
  pageName,
  block,
}) => {
  const { t, language } = useTranslation();
  const aggregate = useAggregate(pageName, block);
  const value = aggregate.data?.groups[0]?.value;

  let shown: React.ReactNode = ' ';
  if (aggregate.isError) {
    shown = <span className="text-sm font-normal">{t('pages.figure.error')}</span>;
  } else if (aggregate.data) {
    // An average of nothing is unknown.
    shown =
      value === null || value === undefined
        ? '–'
        : formatDataNumber(value, aggregate.data.value_format, language);
  }

  return (
    <div className="flex min-w-40 flex-col gap-1 rounded border border-border-subtle bg-neutral-0 px-4 py-3">
      <span className="text-sm text-text-subtle">{block.label}</span>
      {/* While a changed figure loads, the previous one stays, dimmed. */}
      <span
        className={`text-3xl font-semibold text-text-default ${
          aggregate.isFetching ? 'opacity-50' : ''
        }`}>
        {shown}
      </span>
      {isBehind(aggregate.data) ? (
        <span className="text-sm text-text-subtle">{t('pages.aggregate.behind')}</span>
      ) : null}
    </div>
  );
};
