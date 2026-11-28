// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// How a page arranges its blocks. A page function decides the order and what stands in
// which column; everything else follows from the rules checked here.

import { describe, expect, it } from 'vitest';
import { page } from 'vitest/browser';

// The arrangement is what the styles make of the blocks, so this file loads them as
// main.tsx does. The other app tests run without and check behaviour only.
import '@/styles/index.scss';
import PageView from '@/pages/extension-pages/PageView';
import type { PageResponse } from '@/models/pages';
import { renderApp, route } from '@/test/app/support/renderApp';
import {
  type FakeFetchCall,
  type FakeFetchResult,
  useFakeBackend,
} from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const figure = (label: string): PageResponse['blocks'][number] => ({
  type: 'key_figure',
  label,
  source: 'orders',
  params: {},
  measure: 'count',
  field: null,
});

const laidOut: PageResponse = {
  name: 'orders',
  title: 'Orders',
  time_zone: 'UTC',
  blocks: [
    { type: 'text', key: 'name', label: 'Name', value: '', max_length: 20 },
    { type: 'date', key: 'since', label: 'Since', value: null },
    figure('All orders'),
    figure('Open orders'),
    { type: 'heading', text: 'This year' },
    {
      type: 'columns',
      widths: [1, 2],
      columns: [[{ type: 'heading', text: 'Narrow' }], [{ type: 'heading', text: 'Wide' }]],
    },
    { type: 'heading', text: 'Below' },
  ],
};

// A table of six text fields that shares the width with a second column.
const FIELDS = ['Customer', 'Contact', 'City', 'Country', 'Segment', 'Remark'];
const LONG_NAME = 'Bookshop at the corner of the old market square';
const withTable: PageResponse = {
  name: 'customers',
  title: 'Customers',
  time_zone: 'UTC',
  blocks: [
    {
      type: 'columns',
      widths: [2, 1],
      columns: [
        [
          {
            type: 'table',
            key: 'customers',
            source: 'customers',
            params: {},
            columns: null,
            selectable: false,
            search: false,
            page_size: 5,
            sort: null,
            selected: null,
          },
        ],
        [{ type: 'heading', text: 'Beside' }],
      ],
    },
  ],
};
const customers = {
  ITEMS: [
    {
      key: '1',
      data: Object.fromEntries(FIELDS.map(name => [name, name === 'Customer' ? LONG_NAME : 'x'])),
      actions: [],
    },
  ],
  COUNT: 1,
  model: {
    name: 'customers',
    label: 'Customers',
    fields: FIELDS.map(name => ({
      name,
      label: name,
      type: 'string',
      nullable: true,
      primary_key: false,
      virtual: false,
      sortable: true,
      filterable: true,
    })),
  },
};

// A text, a section that is closed at first and one that is open.
const folded: PageResponse = {
  name: 'folded',
  title: 'Folded',
  time_zone: 'UTC',
  blocks: [
    { type: 'paragraph', text: 'Pick a status to narrow the list.' },
    {
      type: 'expander',
      label: 'More filters',
      expanded: false,
      blocks: [{ type: 'text', key: 'name', label: 'Name', value: '', max_length: 20 }],
    },
    {
      type: 'expander',
      label: 'Help',
      expanded: true,
      blocks: [{ type: 'paragraph', text: 'Ask the back office.' }],
    },
  ],
};

const answer = (call: FakeFetchCall): FakeFetchResult => {
  const path = call.url.replace(/^.*\/bff\//, '');
  if (path === 'user/my_wfe_user') return { data: { id: 'ada' } };
  if (path === 'user/pages/orders') return { data: laidOut };
  if (path === 'user/pages/customers') return { data: withTable };
  if (path === 'user/pages/folded') return { data: folded };
  if (path === 'user/pages/customers/sources/customers/records') return { data: customers };
  if (path === 'user/pages/orders/sources/orders/aggregate') {
    return {
      data: {
        groups: [{ group: null, value: 12 }],
        more: false,
        value_type: 'number',
        value_format: null,
        group_type: null,
      },
    };
  }
  throw new Error(`no answer for ${call.method} ${path}`);
};

const text = (content: string) => page.getByText(content, { exact: true });
const box = (content: string): DOMRect => text(content).element().getBoundingClientRect();

describe('The layout of a page', () => {
  it('puts blocks below one another, inputs and key figures in rows, columns side by side', async () => {
    useFakeBackend(answer);
    await page.viewport(1280, 900);
    renderApp([route('/pages/:pageName', <PageView />)], '/pages/orders');
    await expect.element(text('Below')).toBeVisible();
    await expect.element(text('12').first()).toBeVisible();

    // Inputs that follow one another share a row, and so do key figures.
    expect(box('Name').top).toBe(box('Since').top);
    expect(box('Name').left).toBeLessThan(box('Since').left);
    expect(box('All orders').top).toBe(box('Open orders').top);
    expect(box('All orders').left).toBeLessThan(box('Open orders').left);

    // Everything else follows below, in the order the page called it.
    const downwards = ['Name', 'All orders', 'This year', 'Narrow', 'Below'].map(
      content => box(content).top
    );
    expect(downwards).toEqual([...new Set(downwards)].sort((a, b) => a - b));

    // Columns stand side by side, each as wide as its share.
    expect(box('Narrow').top).toBe(box('Wide').top);
    expect(box('Narrow').right).toBeLessThan(box('Wide').left);
    expect(box('Wide').width / box('Narrow').width).toBeCloseTo(2, 1);
  });

  it('keeps a table within its column and cuts a text that is longer than its cell', async () => {
    useFakeBackend(answer);
    await page.viewport(1280, 900);
    renderApp([route('/pages/:pageName', <PageView />)], '/pages/customers');
    await expect.element(text(LONG_NAME)).toBeVisible();

    // The last column ends before the neighbour begins: nothing has to be scrolled to.
    const last = page.getByRole('columnheader', { name: 'Remark' }).element();
    expect(last.getBoundingClientRect().right).toBeLessThanOrEqual(box('Beside').left);

    // The long text ends with its cell and is there in full as a tooltip.
    const cut = text(LONG_NAME).element() as HTMLElement;
    expect(cut.scrollWidth).toBeGreaterThan(cut.clientWidth);
    expect(getComputedStyle(cut).textOverflow).toBe('ellipsis');
    expect(cut.title).toBe(LONG_NAME);
  });

  it('shows a text as it is, and a section as the page says until the user opens or closes it', async () => {
    useFakeBackend(answer);
    await page.viewport(1280, 900);
    renderApp([route('/pages/:pageName', <PageView />)], '/pages/folded');

    await expect.element(text('Pick a status to narrow the list.')).toBeVisible();
    await expect.element(text('Ask the back office.')).toBeVisible();
    expect(text('Name').query()).toBeNull();

    await page.getByRole('button', { name: 'More filters' }).click();
    await expect.element(text('Name')).toBeVisible();

    await page.getByRole('button', { name: 'Help' }).click();
    await expect.poll(() => text('Ask the back office.').query()).toBeNull();
  });

  it('puts columns below one another where the window has no room for them', async () => {
    useFakeBackend(answer);
    await page.viewport(600, 900);
    renderApp([route('/pages/:pageName', <PageView />)], '/pages/orders');
    await expect.element(text('Below')).toBeVisible();

    expect(box('Wide').top).toBeGreaterThan(box('Narrow').bottom);
    expect(box('Below').top).toBeGreaterThan(box('Wide').bottom);
    // A column that stands alone takes the whole width.
    expect(box('Wide').width).toBe(box('Narrow').width);
  });
});
