// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// The state of a page lives in its address, so a reload keeps it and a link shares it.
//
//   status=running            the value of the input `status`
//   orders=4711               the record selected in the table `orders`
//   orders.offset=20          what belongs to the table `orders` alone:
//   orders.sort=title.asc     paging, sorting, search and column filters
//   orders.search=lunch
//   orders.f_status=open
//
// A name without a dot is a value the page function works with; a change renders the
// page again. A name with a dot is the state of one block; a change reloads that block.

export interface TableState {
  offset: number;
  // `<field>.asc` or `<field>.desc`
  sort?: string;
  search: string;
  // Column filters by their request name without the `f_`, such as `status` or `amount_eq`.
  filter: Record<string, string>;
}

const OFFSET = 'offset';
const SORT = 'sort';
const SEARCH = 'search';
const FILTER = 'f_';

/** The values the page function works with: inputs and selections. */
export const pageValues = (params: URLSearchParams): Record<string, string> => {
  const values: Record<string, string> = {};
  params.forEach((value, name) => {
    if (!name.includes('.')) values[name] = value;
  });
  return values;
};

/**
 * Sets the value of an input or the selection of a table; `undefined` removes it. An
 * empty value stays in the address: it is a choice, unlike no choice at all.
 */
export const setPageValue = (params: URLSearchParams, key: string, value?: string): void => {
  if (value === undefined) params.delete(key);
  else params.set(key, value);
};

export const readTableState = (params: URLSearchParams, key: string): TableState => {
  const prefix = `${key}.`;
  const state: TableState = { offset: 0, search: '', filter: {} };
  params.forEach((value, name) => {
    if (!name.startsWith(prefix)) return;
    const part = name.slice(prefix.length);
    if (part === OFFSET) state.offset = Math.max(0, Number(value) || 0);
    else if (part === SORT) state.sort = value;
    else if (part === SEARCH) state.search = value;
    else if (part.startsWith(FILTER)) state.filter[part.slice(FILTER.length)] = value;
  });
  return state;
};

/** Replaces what the address holds for the table `key`; what is empty is left out. */
export const writeTableState = (params: URLSearchParams, key: string, state: TableState): void => {
  const prefix = `${key}.`;
  Array.from(params.keys())
    .filter(name => name.startsWith(prefix))
    .forEach(name => {
      params.delete(name);
    });
  if (state.offset > 0) params.set(`${prefix}${OFFSET}`, String(state.offset));
  if (state.sort) params.set(`${prefix}${SORT}`, state.sort);
  if (state.search) params.set(`${prefix}${SEARCH}`, state.search);
  Object.entries(state.filter).forEach(([name, value]) => {
    if (value !== '') params.set(`${prefix}${FILTER}${name}`, value);
  });
};

/** Sends every table back to its first page, for when an input changed what they show. */
export const resetPaging = (params: URLSearchParams): void => {
  Array.from(params.keys())
    .filter(name => name.endsWith(`.${OFFSET}`))
    .forEach(name => {
      params.delete(name);
    });
};

/** What a table asks the backend for, next to the parameters of its source. */
export const tableQuery = (state: TableState, limit?: number): Record<string, string> => {
  const query: Record<string, string> = {};
  if (limit !== undefined) query.limit = String(limit);
  if (limit !== undefined && state.offset > 0) query[OFFSET] = String(state.offset);
  if (state.sort) query[SORT] = state.sort;
  if (state.search) query[SEARCH] = state.search;
  Object.entries(state.filter).forEach(([name, value]) => {
    if (value !== '') query[`${FILTER}${name}`] = value;
  });
  return query;
};
