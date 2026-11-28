// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import {
  pageValues,
  readTableState,
  resetPaging,
  setPageValue,
  tableQuery,
  writeTableState,
} from '@/pages/extension-pages/urlState';

const address =
  'status=running&orders=4711&orders.offset=20&orders.sort=title.asc&orders.search=lunch' +
  '&orders.f_status=open&orders.f_amount_eq=5&tasks.offset=40';

describe('The state of a page in its address', () => {
  it('gives the page function the names without a dot', () => {
    expect(pageValues(new URLSearchParams(address))).toEqual({ status: 'running', orders: '4711' });
  });

  it('gives a table what carries its key', () => {
    const params = new URLSearchParams(address);

    expect(readTableState(params, 'orders')).toEqual({
      offset: 20,
      sort: 'title.asc',
      search: 'lunch',
      filter: { status: 'open', amount_eq: '5' },
    });
    expect(readTableState(params, 'tasks')).toEqual({ offset: 40, search: '', filter: {} });
    expect(readTableState(params, 'unknown')).toEqual({ offset: 0, search: '', filter: {} });
  });

  it('does not mix up tables whose keys share a beginning', () => {
    const params = new URLSearchParams('order.offset=10&orders.offset=20');

    expect(readTableState(params, 'order').offset).toBe(10);
    expect(readTableState(params, 'orders').offset).toBe(20);
  });

  it('reads a broken offset as the first page', () => {
    expect(readTableState(new URLSearchParams('orders.offset=abc'), 'orders').offset).toBe(0);
    expect(readTableState(new URLSearchParams('orders.offset=-5'), 'orders').offset).toBe(0);
  });

  it('replaces the state of one table and leaves the rest alone', () => {
    const params = new URLSearchParams(address);

    writeTableState(params, 'orders', { offset: 0, search: '', filter: { status: '' } });

    expect(params.toString()).toBe('status=running&orders=4711&tasks.offset=40');
  });

  it('writes what it reads', () => {
    const state = { offset: 20, sort: 'title.desc', search: 'a b', filter: { status: 'open' } };
    const params = new URLSearchParams();

    writeTableState(params, 'orders', state);

    expect(readTableState(params, 'orders')).toEqual(state);
  });

  it('sets and removes a value, and keeps an empty one as a choice', () => {
    const params = new URLSearchParams('status=running&tasks=17');

    setPageValue(params, 'orders', '4711');
    setPageValue(params, 'status', '');
    setPageValue(params, 'tasks', undefined);

    expect(params.toString()).toBe('status=&orders=4711');
    expect(pageValues(params)).toEqual({ status: '', orders: '4711' });
  });

  it('sends every table back to its first page', () => {
    const params = new URLSearchParams(address);

    resetPaging(params);

    expect(readTableState(params, 'orders').offset).toBe(0);
    expect(readTableState(params, 'tasks').offset).toBe(0);
    expect(readTableState(params, 'orders').search).toBe('lunch');
    expect(params.get('orders')).toBe('4711');
  });

  it('turns the state of a table into what it asks the backend for', () => {
    expect(tableQuery(readTableState(new URLSearchParams(address), 'orders'), 10)).toEqual({
      limit: '10',
      offset: '20',
      sort: 'title.asc',
      search: 'lunch',
      f_status: 'open',
      f_amount_eq: '5',
    });
    expect(tableQuery({ offset: 0, search: '', filter: {} }, 25)).toEqual({ limit: '25' });
  });
});
