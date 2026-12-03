// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// The admin details page of an instance hides empty service results in the task data.
// The choice to show them stays while the admin switches between tasks and is reset
// when the page is left.

import { page } from 'vitest/browser';

import AdminWorkflowDetailsTasksSection from '@/pages/admin/workflows/details/components/TasksSection';
import AdminTaskDetails from '@/pages/admin/tasks/details/AdminTaskDetails';
import { renderApp, route } from '@/test/app/support/renderApp';
import { createFakeBff } from '@/test/app/support/fakeBff';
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

const world = () =>
  createFakeBff({
    currentUser: admin,
    users: [admin],
    instances: [{ id: 'inst-4711', name: 'OrderApproval', title: 'Order 4711' }],
    tasks: [
      {
        id: 'task-lookup',
        title: 'Look up order',
        instanceId: 'inst-4711',
        assignedUserId: null,
        data: { order: 4711, result_Lookup: null },
      },
      {
        id: 'task-notify',
        title: 'Notify buyer',
        instanceId: 'inst-4711',
        assignedUserId: null,
        data: { order: 4711, result_Lookup: null, result_Notify: null },
      },
    ],
  });

const routes = [
  route('/admin/workflows/:workflowId', <AdminWorkflowDetailsTasksSection />),
  route('/admin/all-tasks/:taskId', <AdminTaskDetails />),
];

const label = (name: string) => page.getByText(`${name}:`, { exact: true });
const showEmptyResults = () => page.getByRole('checkbox', { name: 'Show empty service results' });
const selectTask = async (title: string) => {
  await page.getByText(title, { exact: true }).click();
};

describe('Empty service results on the admin details page of an instance', () => {
  beforeEach(() => {
    useFakeBackend(world().handle);
  });

  it('keeps showing them across tasks and hides them again after leaving the page', async () => {
    const app = renderApp(routes, '/admin/workflows/inst-4711');

    await selectTask('Look up order');
    await expect.element(label('order')).toBeVisible();
    expect(label('result_Lookup').query()).toBeNull();

    await showEmptyResults().click();
    await expect.element(label('result_Lookup')).toBeVisible();

    await selectTask('Notify buyer');
    await expect.element(label('result_Notify')).toBeVisible();
    await expect.element(showEmptyResults()).toHaveAttribute('aria-checked', 'true');

    await app.navigate('/admin/all-tasks/task-notify');
    await expect
      .element(page.getByText('Task Details: Notify buyer', { exact: true }))
      .toBeVisible();
    await app.navigate('/admin/workflows/inst-4711');
    await expect.element(page.getByText('No selected task', { exact: true })).toBeVisible();
    await selectTask('Notify buyer');
    await expect.element(label('order')).toBeVisible();
    expect(label('result_Notify').query()).toBeNull();
  });
});
