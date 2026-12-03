// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import { render, screen } from '@testing-library/react';
import React from 'react';
import { describe, expect, it } from 'vitest';

import { WeJsonTree } from '@/utils/components/WeJsonTree';

describe('WeJsonTree', () => {
  const data = { name: 'Bodo', amount: 3, empty: null, items: [{ id: 'a' }] };

  it('shows the top level and keeps nested values collapsed when not expanded', () => {
    const { container } = render(<WeJsonTree data={data} expanded={false} />);

    expect(screen.getByText('"Bodo"')).toBeTruthy();
    expect(screen.getByText('3')).toBeTruthy();
    expect(screen.getByText('null')).toBeTruthy();
    expect(screen.getByText('Array(1)')).toBeTruthy();

    const details = container.querySelectorAll('details');
    expect(details).toHaveLength(2);
    details.forEach(node => {
      expect(node.open).toBe(false);
    });
  });

  it('opens every nested value when expanded', () => {
    const { container } = render(<WeJsonTree data={data} expanded />);

    const details = container.querySelectorAll('details');
    expect(details).toHaveLength(2);
    details.forEach(node => {
      expect(node.open).toBe(true);
    });
  });
});
