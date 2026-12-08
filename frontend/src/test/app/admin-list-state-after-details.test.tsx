// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// An admin narrows a list down, opens one entry and goes back. The list has to come back
// the way it was left - not reset to the unfiltered first page.

import { page } from 'vitest/browser';

import AdminWorkflows from '@/pages/admin/workflows/AdminWorkflows';
import { renderApp, route } from '@/test/app/support/renderApp';
import { createFakeBff, type FakeBff } from '@/test/app/support/fakeBff';
import { useFakeBackend } from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const admin = {
  id: 'user-admin',
  full_name: 'Ada Admin',
  email: 'ada@example.com',
  workflows_the_user_is_admin_for: ['OrderApproval'],
};

const routes = [
  route('/admin/workflows', <AdminWorkflows />),
  route('/admin/workflows/:workflowId', <p>Workflow details</p>),
];

const text = (content: string) => page.getByText(content, { exact: true });

describe('Admin workflow list after opening a workflow', () => {
  let bff: FakeBff;

  beforeEach(() => {
    bff = createFakeBff({
      currentUser: admin,
      users: [admin],
      instances: [
        { id: 'inst-4711', name: 'OrderApproval', title: 'Order 4711' },
        { id: 'inst-4712', name: 'OrderApproval', title: 'Order 4712' },
      ],
      tasks: [],
    });
    useFakeBackend(bff.handle);
  });

  it('keeps the search after going back from the details', async () => {
    const app = renderApp(routes, '/admin/workflows');
    await expect.element(text('Order 4711')).toBeVisible();

    await page.getByRole('textbox').fill('4712');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expect.poll(() => text('Order 4711').query()).toBeNull();

    await app.navigate('/admin/workflows/inst-4712');
    await expect.element(text('Workflow details')).toBeVisible();
    await app.router.navigate(-1);

    await expect.element(text('Order 4712')).toBeVisible();
    expect(text('Order 4711').query()).toBeNull();
    await expect.element(page.getByRole('textbox')).toHaveValue('4712');
    expect(bff.callsTo('admin/all_workflow_instances').at(-1)?.queryParams?.search).toBe('4712');
  });
});
