// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import { render } from '@testing-library/react';
import { page } from 'vitest/browser';
import { Provider } from 'react-redux';
import { legacy_createStore } from 'redux';
import { ThemeProvider } from '@ui5/webcomponents-react';
import { I18nProvider } from '@/i18n';
import WeEditableDataSection from '@/utils/components/WeEditableDataSection';
import { postRequest } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';

const renderEditor = (data: object = { name: 'Before' }, showEmptyResults = false) => {
  const onShowEmptyResultsChange = vi.fn();
  const store = legacy_createStore(() => ({ data: {}, ui: { loading: {} } }));
  const dispatch = vi.spyOn(store, 'dispatch');
  render(
    <I18nProvider>
      <Provider store={store}>
        <ThemeProvider>
          <WeEditableDataSection
            taskId="task-1"
            data={data}
            showEmptyResults={showEmptyResults}
            onShowEmptyResultsChange={onShowEmptyResultsChange}
          />
        </ThemeProvider>
      </Provider>
    </I18nProvider>
  );
  return { dispatch, onShowEmptyResultsChange };
};

const serviceData = { name: 'Bodo', result_Lookup: null, result_Found: { id: 42 } };

it('previews unsaved JSON and keeps it when returning to the editor and saving', async () => {
  const { dispatch } = renderEditor();
  await page.getByRole('button', { name: 'Edit JSON', exact: true }).click();
  const draft = '{"name":"After","count":0}';
  await page.getByRole('textbox').fill(draft);
  await page.getByRole('button', { name: 'Tree view', exact: true }).click();
  await expect.element(page.getByText('"After"', { exact: true })).toBeVisible();
  await expect.element(page.getByText('"Before"', { exact: true })).not.toBeInTheDocument();
  await page.getByRole('button', { name: 'Edit JSON', exact: true }).click();
  await expect.element(page.getByRole('textbox')).toHaveValue(draft);
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  expect(dispatch).toHaveBeenCalledWith(
    postRequest(WeDataKey.ADMIN_REPLACE_TASK_DATA, {
      task_id: 'task-1',
      data: { name: 'After', count: 0 },
    })
  );
});

it('blocks the preview for invalid or cleared JSON and enables it again after correction', async () => {
  renderEditor();
  await page.getByRole('button', { name: 'Edit JSON', exact: true }).click();
  for (const draft of ['{', '']) {
    await page.getByRole('textbox').fill(draft);
    await expect
      .element(page.getByRole('button', { name: 'Tree view', exact: true }))
      .toBeDisabled();
  }
  await page.getByRole('textbox').fill('null');
  await page.getByRole('button', { name: 'Tree view', exact: true }).click();
  await expect.element(page.getByText('null', { exact: true })).toBeVisible();
});

it('hides empty service results in the tree by default and keeps them when editing', async () => {
  const { onShowEmptyResultsChange } = renderEditor(serviceData);
  await expect.element(page.getByText('result_Found:', { exact: true })).toBeVisible();
  expect(page.getByText('result_Lookup:', { exact: true }).query()).toBeNull();
  await page.getByRole('checkbox', { name: 'Show empty service results' }).click();
  expect(onShowEmptyResultsChange).toHaveBeenCalledWith(true);
  await page.getByRole('button', { name: 'Edit JSON', exact: true }).click();
  await expect
    .element(page.getByRole('textbox'))
    .toHaveValue(JSON.stringify(serviceData, undefined, 2));
});

it('offers the checkbox only when there are empty service results', async () => {
  renderEditor({ name: 'Bodo', result_Found: { id: 42 } });
  await expect.element(page.getByText('result_Found:', { exact: true })).toBeVisible();
  expect(page.getByRole('checkbox', { name: 'Show empty service results' }).query()).toBeNull();
});

it('shows empty service results when switched on', async () => {
  renderEditor(serviceData, true);
  await expect.element(page.getByText('result_Lookup:', { exact: true })).toBeVisible();
});

it('shows the tree expanded and collapses and expands all levels', async () => {
  renderEditor({ order: { position: { article: 'Pen' } } });
  const article = page.getByText('"Pen"', { exact: true });
  await expect.element(article).toBeVisible();
  await page.getByRole('button', { name: 'Collapse all', exact: true }).click();
  await expect.element(article).not.toBeVisible();
  await page.getByRole('button', { name: 'Expand all', exact: true }).click();
  await expect.element(article).toBeVisible();
});
