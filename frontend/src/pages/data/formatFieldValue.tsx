// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React from 'react';
import { Icon } from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/download';
import { environment } from '@/environment';
import { DataFieldSchema, DataFileRef } from '@/models/dataViewer';
import { type useTranslation } from '@/i18n';
import { formatDataNumber } from '@/utils/format/formatNumber';

type Translate = ReturnType<typeof useTranslation>['t'];

// The routes of one record, under the page and the source that deliver it.
export const recordApiPath = (pageName: string, source: string, key: string): string =>
  `user/pages/${encodeURIComponent(pageName)}/sources/${encodeURIComponent(
    source
  )}/records/${encodeURIComponent(key)}`;

// A file is addressed by the version of the record that holds it. `params` are the
// parameters of the source as JSON, as for every route of the record.
export const recordFileUrl = (
  recordPath: string,
  version: unknown,
  hash: string | null | undefined,
  params: string
): string =>
  `${environment.pagesApiUrl}${recordPath}/versions/${String(
    version
  )}/attachments/${encodeURIComponent(String(hash))}?params=${encodeURIComponent(params)}`;

export interface FormatFieldCtx {
  language: string;
  t: Translate;
  // Where a file of the record is downloaded. Without it, files show their name only.
  fileUrl?: (ref: DataFileRef) => string;
}

const renderFileRefs = (refs: DataFileRef[], ctx: FormatFieldCtx): React.ReactNode => {
  if (!Array.isArray(refs) || refs.length === 0) return null;
  const { fileUrl } = ctx;
  return (
    <div className="flex flex-col">
      {refs.map((ref, idx) =>
        fileUrl ? (
          // A real anchor: keyboard-focusable, announced as a link, and middle-click/
          // "open in new tab" work — unlike a span with window.open.
          <a
            key={`${ref.hash ?? idx}`}
            href={fileUrl(ref)}
            target="_blank"
            rel="noopener noreferrer"
            className="text-brand-primary underline inline-flex items-center gap-1">
            <Icon name="download" className="w-4 h-4" />
            {ref.filename ?? ref.hash}
          </a>
        ) : (
          <span key={`${ref.hash ?? idx}`}>{ref.filename ?? ref.hash}</span>
        )
      )}
    </div>
  );
};

/**
 * Render a single field value the same way in the table and on the detail page.
 * Type-driven: currency/number via the format hint, localized date/datetime,
 * boolean as yes/no, file as download links, everything else as text.
 */
export const formatFieldValue = (
  field: DataFieldSchema,
  value: unknown,
  ctx: FormatFieldCtx
): React.ReactNode => {
  switch (field.type) {
    case 'number':
    case 'decimal':
      return formatDataNumber(value, field.format, ctx.language);
    case 'date':
      if (!value) return null;
      // A day without a time is read as midnight UTC; shown in UTC it stays that day everywhere.
      return new Date(String(value)).toLocaleDateString(
        ctx.language,
        String(value).length === 10 ? { timeZone: 'UTC' } : undefined
      );
    case 'datetime':
      return value ? new Date(String(value)).toLocaleString(ctx.language) : null;
    case 'boolean':
      if (value === null || value === undefined) return null;
      return value ? ctx.t('data.yes') : ctx.t('data.no');
    case 'file':
      return renderFileRefs((value ?? []) as DataFileRef[], ctx);
    default:
      if (value === null || value === undefined) return null;
      // A field that names its values shows the name; the record keeps the value.
      return field.values?.[String(value)] ?? String(value);
  }
};
