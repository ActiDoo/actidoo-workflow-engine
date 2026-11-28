// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// How a chart writes out its groups and the ticks of its value axis.

import { type useTranslation } from '@/i18n';
import { type DataDisplayType } from '@/models/dataViewer';
import { parseCurrencyFormat } from '@/utils/format/formatNumber';

type Translate = ReturnType<typeof useTranslation>['t'];

/**
 * The name of a time bucket (2026-03-02, 2026-W10, 2026-03, 2026) in the language of the
 * reader: short for an axis, long for a tooltip.
 */
export const formatBucket = (
  bucket: string,
  name: string,
  language: string,
  length: 'short' | 'long'
): string => {
  // A bucket names a calendar day or month of the deployment's time zone. It is written
  // as that day, whatever the time zone of the reader.
  const written = (day: string, options: Intl.DateTimeFormatOptions): string =>
    new Date(`${day}T00:00:00Z`).toLocaleDateString(language, { ...options, timeZone: 'UTC' });
  switch (bucket) {
    case 'day':
      return written(
        name,
        length === 'short' ? { day: 'numeric', month: 'short' } : { dateStyle: 'medium' }
      );
    case 'month':
      // With the full year: "Mar 26" would read as a day.
      return written(`${name}-01`, { month: length, year: 'numeric' });
    default:
      // A week and a year read the same in every language.
      return name;
  }
};

/** A value of the field a chart groups by, written as a table writes such a value. */
export const formatGroup = (
  group: unknown,
  type: DataDisplayType | null,
  language: string,
  t: Translate,
  values?: Record<string, string> | null
): string => {
  if (group === null || group === undefined || group === '') return t('pages.chart.noValue');
  const label = values?.[String(group)];
  if (label !== undefined) return label;
  switch (type) {
    case 'boolean':
      return t(group ? 'data.yes' : 'data.no');
    case 'date':
      // A day without a time is read as midnight UTC; shown in UTC it stays that day everywhere.
      return new Date(String(group)).toLocaleDateString(
        language,
        String(group).length === 10 ? { timeZone: 'UTC' } : undefined
      );
    case 'datetime':
      return new Date(String(group)).toLocaleString(language);
    default:
      return String(group);
  }
};

/**
 * Writes the ticks of a value axis that reaches `reach`: without decimals where the
 * ticks are whole, and shortened (10K) once the axis reaches ten thousand.
 */
export const axisFormatter = (
  format: string | null | undefined,
  language: string,
  reach: number
): Intl.NumberFormat => {
  const options: Intl.NumberFormatOptions =
    reach >= 10000
      ? { notation: 'compact', maximumFractionDigits: 1 }
      : { maximumFractionDigits: reach < 10 ? 2 : 0 };
  const currency = parseCurrencyFormat(format);
  if (currency) {
    try {
      return new Intl.NumberFormat(language, { ...options, style: 'currency', currency });
    } catch {
      // Not a currency after all: plain numbers.
    }
  }
  return new Intl.NumberFormat(language, options);
};
