// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { render } from '@testing-library/react';
import { page } from 'vitest/browser';
import { Provider } from 'react-redux';
import { legacy_createStore } from 'redux';
import { MemoryRouter } from 'react-router-dom';
import { ThemeProvider } from '@ui5/webcomponents-react';
import { I18nProvider } from '@/i18n';
import { DialogStartWorkflow } from '@/utils/fragments/DialogStartWorkflow';
import { postRequest } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';

const NO_MANUAL_START = 'Cannot be started manually, started automatically when needed';

const renderDialog = () => {
  const store = legacy_createStore(() => ({
    data: {
      [WeDataKey.WORKFLOWS]: {
        data: {
          workflows: [
            { name: 'Expense', title: 'Expense approval', manual_start: true },
            { name: 'ApiSignUp', title: 'API sign-up', manual_start: false },
          ],
        },
      },
    },
    ui: { loading: {} },
  }));
  const dispatch = vi.spyOn(store, 'dispatch');
  render(
    <I18nProvider>
      <Provider store={store}>
        <ThemeProvider>
          <MemoryRouter>
            <DialogStartWorkflow />
          </MemoryRouter>
        </ThemeProvider>
      </Provider>
    </I18nProvider>
  );
  return dispatch;
};

it('shows a workflow without manual start with a label and tooltip instead of start and pin', async () => {
  const dispatch = renderDialog();
  await page.getByRole('button', { name: 'Start workflow', exact: true }).click();

  await expect.element(page.getByText('API sign-up', { exact: true })).toBeVisible();
  await expect.element(page.getByText('Start', { exact: true })).toHaveLength(1);
  await expect.element(page.getByText('Automatic', { exact: true })).toBeVisible();
  await expect.element(page.getByRole('tooltip')).toHaveTextContent(NO_MANUAL_START);
  await expect.element(page.getByLabelText('Pin workflow', { exact: true })).toHaveLength(1);

  await page.getByText('Start', { exact: true }).click();
  expect(dispatch).toHaveBeenCalledWith(postRequest(WeDataKey.START_WORKFLOW, { name: 'Expense' }));
});
