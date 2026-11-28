// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { describe, expect, it } from 'vitest';
import { axisFormatter, formatBucket, formatGroup } from '@/pages/extension-pages/chartFormat';

const t = (key: string): string => key;

describe('formatBucket', () => {
  it('writes a day and a month in the language of the reader', () => {
    expect(formatBucket('day', '2026-03-02', 'en-US', 'short')).toBe('Mar 2');
    expect(formatBucket('day', '2026-03-02', 'en-US', 'long')).toBe('Mar 2, 2026');
    expect(formatBucket('day', '2026-03-02', 'de-DE', 'long')).toBe('02.03.2026');
    expect(formatBucket('month', '2026-03', 'en-US', 'short')).toBe('Mar 2026');
    expect(formatBucket('month', '2026-03', 'en-US', 'long')).toBe('March 2026');
    expect(formatBucket('month', '2026-03', 'de-DE', 'long')).toBe('März 2026');
  });

  it('leaves a week and a year as they are named', () => {
    expect(formatBucket('week', '2026-W10', 'de-DE', 'short')).toBe('2026-W10');
    expect(formatBucket('year', '2026', 'en-US', 'long')).toBe('2026');
  });
});

describe('formatGroup', () => {
  it('writes a value by the type of its field', () => {
    expect(formatGroup('Travel', 'string', 'en-US', t)).toBe('Travel');
    expect(formatGroup(true, 'boolean', 'en-US', t)).toBe('data.yes');
    expect(formatGroup(false, 'boolean', 'en-US', t)).toBe('data.no');
    expect(formatGroup('2026-03-02', 'date', 'en-US', t)).toBe('3/2/2026');
  });

  it('writes a day as that day west of UTC', () => {
    const zone = process.env.TZ;
    process.env.TZ = 'America/New_York';
    try {
      expect(formatGroup('2026-11-01', 'date', 'en-US', t)).toBe('11/1/2026');
      expect(formatBucket('day', '2026-11-01', 'en-US', 'long')).toBe('Nov 1, 2026');
    } finally {
      process.env.TZ = zone;
    }
  });

  it('writes the label that the field declares for a value', () => {
    const values = { running: 'In progress' };
    expect(formatGroup('running', 'string', 'en-US', t, values)).toBe('In progress');
    expect(formatGroup('cancelled', 'string', 'en-US', t, values)).toBe('cancelled');
  });

  it('names the group of the records without a value', () => {
    expect(formatGroup(null, 'string', 'en-US', t)).toBe('pages.chart.noValue');
  });
});

describe('axisFormatter', () => {
  it('writes whole ticks without decimals and shortens a far-reaching axis', () => {
    expect(axisFormatter(null, 'en-US', 400).format(200)).toBe('200');
    expect(axisFormatter(null, 'en-US', 4).format(0.5)).toBe('0.5');
    expect(axisFormatter(null, 'en-US', 40000).format(20000)).toBe('20K');
    expect(axisFormatter('currency:EUR', 'en-US', 400).format(200)).toBe('€200');
    expect(axisFormatter('currency:EUR', 'en-US', 40000).format(20000)).toBe('€20K');
  });

  it('falls back to plain numbers for an unknown currency', () => {
    expect(axisFormatter('currency:nonsense', 'en-US', 400).format(200)).toBe('200');
  });
});
