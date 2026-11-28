// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { afterEach, describe, expect, it } from 'vitest';
import { DataFieldSchema } from '@/models/dataViewer';
import { formatFieldValue, FormatFieldCtx } from '@/pages/data/formatFieldValue';

const ctx: FormatFieldCtx = { language: 'en-US', t: (key: string) => key };
const dateField: DataFieldSchema = {
  name: 'day',
  label: 'Day',
  type: 'date',
  nullable: true,
  primary_key: false,
  virtual: false,
  sortable: true,
  filterable: true,
};
const zone = process.env.TZ;

describe('a date field', () => {
  afterEach(() => {
    process.env.TZ = zone;
  });

  it('shows its day west of UTC', () => {
    process.env.TZ = 'America/New_York';
    expect(formatFieldValue(dateField, '2026-11-01', ctx)).toBe('11/1/2026');
  });

  it('shows the local day of a time', () => {
    process.env.TZ = 'America/New_York';
    expect(formatFieldValue(dateField, '2026-11-01T02:00:00+00:00', ctx)).toBe('10/31/2026');
  });
});
