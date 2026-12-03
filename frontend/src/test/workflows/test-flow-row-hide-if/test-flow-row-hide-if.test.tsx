// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// Workflow: backend/actidoo_wfe/wf/testdata/processes/TestFlow_RowHideIf — see ../README.md.
//
// Row_risk: two text views without a width and a radio that shows one of them. Row_fixed:
// field_a and field_b with 8 columns each; the checkbox hide_a hides field_a.

import { page } from 'vitest/browser';
import { renderTaskForm } from '@/test/workflows/support/renderTaskForm';
import { useFakeBackend } from '@/test/support/fakeFetchService';
import form010 from './form010-fill.fixture.json';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

useFakeBackend(({ url }) => {
  throw new Error(`Unexpected request in test: ${url}`);
});

beforeEach(async () => {
  await page.viewport(1280, 900);
});

const columnOf = (element: Element) => {
  const row = element.closest('.pc-row') as HTMLElement;
  const column = [...row.children].find(child => child.contains(element)) as HTMLElement;
  return { row, column };
};

describe('Test Flow Row Hide If — Form010', () => {
  it('lets the visible text view take the place of the hidden one', async () => {
    renderTaskForm(form010);
    const fiveYears = page.getByText('Commitment to after sales > 5 years');
    const tenYears = page.getByText('Commitment to after sales > 10 years');

    await expect.element(fiveYears).toBeVisible();
    await page.getByRole('radio', { name: '10 years' }).click();
    await expect.element(fiveYears).not.toBeInTheDocument();
    await expect.element(tenYears).toBeVisible();

    const { row, column } = columnOf(await tenYears.findElement());
    expect(row.children).toHaveLength(2);
    expect(column.getBoundingClientRect().left).toBe(row.getBoundingClientRect().left);
    expect(column.getBoundingClientRect().width).toBeCloseTo(
      row.children[1].getBoundingClientRect().width,
      0
    );
  });

  it('moves a field with a fixed width left and keeps its width', async () => {
    const { field } = renderTaskForm(form010);
    await expect.element(field('field_a')).toBeVisible();
    const before = columnOf(await field('field_b').findElement()).column.getBoundingClientRect();

    await page.getByRole('checkbox', { name: 'Hide field A' }).click();
    await expect.element(field('field_a')).not.toBeInTheDocument();

    const { row, column } = columnOf(await field('field_b').findElement());
    expect(row.children).toHaveLength(1);
    expect(column.getBoundingClientRect().left).toBe(row.getBoundingClientRect().left);
    expect(column.getBoundingClientRect().width).toBeCloseTo(before.width, 0);
  });
});
