// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import { page } from 'vitest/browser';
import '@ui5/webcomponents-react/dist/Assets';
import { Navigate } from 'react-router-dom';

import About from '@/pages/about/About';
import AboutHelp from '@/pages/about/AboutHelp';
import AboutNotices from '@/pages/about/AboutNotices';
import Statistics from '@/pages/statistics/Statistics';
import AdminInfo from '@/pages/admin/info/AdminInfo';
import { renderApp } from '@/test/app/support/renderApp';
import { createFakeBff } from '@/test/app/support/fakeBff';
import { useFakeBackend } from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const owner = {
  id: 'user-owner',
  full_name: 'Olivia Owner',
  email: 'olivia@example.com',
  workflows_the_user_is_admin_for: ['OrderApproval'],
};
const bob = {
  id: 'user-bob',
  full_name: 'Bob Builder',
  email: 'bob@example.com',
  workflows_the_user_is_admin_for: [],
};

const world = (currentUser: typeof owner) =>
  createFakeBff({
    currentUser,
    users: [owner, bob],
    instances: [{ id: 'inst-4711', name: 'OrderApproval', title: 'Order 4711' }],
    tasks: [],
  });

const routes = [
  {
    path: '/about',
    element: <About />,
    children: [
      { index: true, element: <Navigate to="help" replace /> },
      { path: 'help', element: <AboutHelp /> },
      { path: 'statistics', element: <Statistics /> },
      { path: 'system', element: <AdminInfo /> },
      { path: 'notices', element: <AboutNotices /> },
    ],
  },
];

const text = (content: string) => page.getByText(content, { exact: true });
const tab = (name: string) => page.getByRole('tab', { name, exact: true });
const graph = () => document.querySelector('#legend-container');

describe('Information page', () => {
  it('shows statistics and system information as tabs to every user, without the graph', async () => {
    useFakeBackend(world(bob).handle);
    const app = renderApp(routes, '/about/statistics');

    await expect.element(tab('Help')).toBeInTheDocument();
    await expect.element(tab('Statistics')).toBeInTheDocument();
    await expect.element(tab('System Information')).toBeInTheDocument();
    await expect.element(text('OrderApproval')).toBeVisible();
    expect(graph()).toBeNull();

    await app.navigate('/about/system');
    await expect.element(text('backend-sha')).toBeVisible();
  });

  it('shows the graph to a workflow owner', async () => {
    useFakeBackend(world(owner).handle);
    renderApp(routes, '/about/statistics');

    await expect.element(text('OrderApproval')).toBeVisible();
    await vi.waitFor(() => {
      expect(graph()).not.toBeNull();
    });
  });
});
