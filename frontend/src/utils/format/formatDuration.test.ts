// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { formatDuration } from '@/utils/format/formatDuration';

const SECOND = 1000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

describe('formatDuration', () => {
  it('names the two largest units a span fills', () => {
    expect(formatDuration(2 * DAY + 3 * HOUR + 4 * MINUTE, 'en')).toBe('2 days 3 hr');
    expect(formatDuration(3 * HOUR + 4 * MINUTE + 5 * SECOND, 'en')).toBe('3 hr 4 min');
    expect(formatDuration(4 * MINUTE + 5 * SECOND, 'en')).toBe('4 min 5 sec');
  });

  it('leaves out a unit the span does not fill', () => {
    expect(formatDuration(2 * DAY + 4 * MINUTE, 'en')).toBe('2 days 4 min');
    expect(formatDuration(5 * MINUTE, 'en')).toBe('5 min');
  });

  it('shows a span below a second as no seconds', () => {
    expect(formatDuration(0, 'en')).toBe('0 sec');
    expect(formatDuration(-5 * SECOND, 'en')).toBe('0 sec');
  });

  it('spells the units in the language', () => {
    expect(formatDuration(2 * DAY + 3 * HOUR, 'de')).toBe('2 Tg. 3 Std.');
  });
});
