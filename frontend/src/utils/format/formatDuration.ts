// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

const UNITS: Array<[unit: 'day' | 'hour' | 'minute' | 'second', milliseconds: number]> = [
  ['day', 86_400_000],
  ['hour', 3_600_000],
  ['minute', 60_000],
  ['second', 1000],
];

/**
 * A span of time in the two largest units it fills, such as "2 days 3 hr" or "5 min".
 * Units and their spelling follow the language.
 */
export const formatDuration = (milliseconds: number, language: string): string => {
  let rest = Math.max(0, milliseconds);
  const parts: string[] = [];
  for (const [unit, size] of UNITS) {
    const count = Math.floor(rest / size);
    rest -= count * size;
    // The smallest unit stands in when the span fills none.
    if (count > 0 || (unit === 'second' && parts.length === 0)) {
      parts.push(
        new Intl.NumberFormat(language, { style: 'unit', unit, unitDisplay: 'short' }).format(count)
      );
    }
    if (parts.length === 2) break;
  }
  return parts.join(' ');
};
