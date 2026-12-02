// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import { page } from 'vitest/browser';

import OpenTasks from '@/pages/tasks/open/OpenTasks';
import CompletedTasks from '@/pages/tasks/completed/CompletedTasks';
import { renderApp, route } from '@/test/app/support/renderApp';
import { useFakeBackend, type FakeFetchCall } from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const user = {
  id: 'user-ada',
  full_name: 'Ada Lovelace',
  email: 'ada@example.com',
  workflows_the_user_is_admin_for: [],
};

const instance = {
  id: 'inst-4711',
  name: 'TestFlow_TaskDates',
  title: 'Order 4711',
  created_at: '2026-11-18T10:15:00Z',
};

const openInstance = {
  ...instance,
  is_completed: false,
  completed_at: null,
  active_tasks: [
    { id: 'task-2', title: 'Second step', created_at: '2026-11-20T14:05:00Z', completed_at: null },
    {
      id: 'task-1',
      title: 'Parallel task',
      created_at: '2026-11-19T09:47:00Z',
      completed_at: null,
    },
  ],
};

const completedInstance = {
  ...instance,
  is_completed: true,
  completed_at: '2026-11-21T16:30:00Z',
  completed_tasks: [
    {
      id: 'task-4',
      title: 'First step',
      created_at: '2026-11-19T09:47:00Z',
      completed_at: '2026-11-20T14:05:00Z',
    },
    {
      id: 'task-3',
      title: 'Start',
      created_at: '2026-11-18T10:16:00Z',
      completed_at: '2026-11-18T10:20:00Z',
    },
  ],
};

const handle = ({ method, url }: FakeFetchCall) => {
  const route = `${method} ${url.replace(/^.*\/bff\//, '').replace(/\?.*$/, '')}`;
  switch (route) {
    case 'POST user/my_wfe_user':
      return { data: user };
    case 'POST user/workflow_instances_with_tasks/ready':
      return { data: { ITEMS: [openInstance], NEXT_CURSOR: null } };
    case 'POST user/workflow_instances_with_tasks/completed':
      return { data: { ITEMS: [completedInstance], NEXT_CURSOR: null } };
    default:
      throw new Error(`no handler for ${route}`);
  }
};

const dateWithTime = (value: string) =>
  new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(value)
  );

const text = (content: string) => page.getByText(content, { exact: true });

const expectDate = async (label: string, date: string, value: string) => {
  await expect.element(text(label)).toBeVisible();
  await expect.element(page.getByTitle(dateWithTime(value))).toHaveTextContent(date);
};

describe('Info popover of the task list', () => {
  beforeEach(() => {
    useFakeBackend(handle);
  });

  it('shows when the workflow started and the earliest task arrived', async () => {
    renderApp([route('/tasks/open', <OpenTasks />)], '/tasks/open');

    await page.getByRole('button', { name: 'More information' }).click();

    await expectDate('Workflow started', 'Nov 18, 2026', instance.created_at);
    await expectDate('Task received', 'Nov 19, 2026', '2026-11-19T09:47:00Z');
    expect(text('Workflow completed').query()).toBeNull();
    expect(text('Task completed').query()).toBeNull();
  });

  it('also shows when the workflow and the latest task were completed', async () => {
    renderApp([route('/tasks/completed', <CompletedTasks />)], '/tasks/completed');

    await page.getByRole('button', { name: 'More information' }).click();

    await expectDate('Workflow started', 'Nov 18, 2026', instance.created_at);
    await expectDate('Workflow completed', 'Nov 21, 2026', completedInstance.completed_at);
    await expectDate('Task received', 'Nov 18, 2026', '2026-11-18T10:16:00Z');
    await expectDate('Task completed', 'Nov 20, 2026', '2026-11-20T14:05:00Z');
  });
});
