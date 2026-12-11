// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// The areas are the part of the menu that extensions fill: an overview of the areas,
// and inside an area a side navigation with its pages, data models and workflow starts.

import { Outlet } from 'react-router-dom';
import { page } from 'vitest/browser';

import AreaLayout, { AreaIndex, AreaNoTask } from '@/pages/areas/AreaLayout';
import AreasOverview from '@/pages/areas/AreasOverview';
import PageView from '@/pages/extension-pages/PageView';
import SingleTask from '@/pages/tasks/content/single-task/SingleTask';
import TaskContent from '@/pages/tasks/content/TaskContent';
import { WorkflowState } from '@/models/models';
import type { Area, PageResponse } from '@/models/pages';
import { DialogStartWorkflow } from '@/utils/fragments/DialogStartWorkflow';
import { renderApp } from '@/test/app/support/renderApp';
import { createFakeBff, type FakeBff, type FakePage } from '@/test/app/support/fakeBff';
import { useFakeBackend } from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const user = {
  id: 'user-ada',
  full_name: 'Ada Admin',
  email: 'ada@example.com',
  workflows_the_user_is_admin_for: [],
};

// A page that shows nothing but its title is enough to tell which one is open.
const titled = (name: string, title: string): FakePage => ({
  render: (): PageResponse => ({ name, title, time_zone: 'UTC', blocks: [] }),
  records: () => {
    throw new Error('no table on this page');
  },
});

const sales: Area = {
  id: 'sales',
  label: 'Sales',
  entries: [
    { kind: 'page', target: 'orders', label: 'Open orders' },
    { kind: 'page', target: 'customers', label: 'Customers' },
    { kind: 'workflow_start', target: 'OrderApproval', label: 'Approve an order' },
  ],
};
const dataArea: Area = {
  id: 'data',
  label: 'Data',
  entries: [{ kind: 'page', target: 'records', label: 'Records' }],
};

const routes = [
  { path: '/areas', element: <AreasOverview /> },
  {
    path: '/areas/:areaId',
    element: <AreaLayout />,
    children: [
      { index: true, element: <AreaIndex /> },
      { path: 'pages/:pageName', element: <PageView /> },
    ],
  },
];

// An area that is about a workflow, inside the frame of the application: the start
// dialog of the header is what opens a started instance.
const approvals: Area = {
  ...sales,
  id: 'approvals',
  label: 'Approvals',
  workflows: ['OrderApproval'],
};
const workplace = [
  {
    element: (
      <>
        <DialogStartWorkflow />
        <Outlet />
      </>
    ),
    children: [
      {
        path: '/areas/:areaId',
        element: <AreaLayout />,
        children: [
          { index: true, element: <AreaIndex /> },
          { path: 'pages/:pageName', element: <PageView /> },
          { path: 'instances', element: <AreaNoTask /> },
          {
            path: 'instances/:workflowId',
            element: <TaskContent state={WorkflowState.READY} />,
          },
          {
            path: 'instances/:workflowId/:taskId',
            element: <SingleTask state={WorkflowState.READY} />,
          },
        ],
      },
      { path: '/tasks/open/:workflowId', element: <div>Task view</div> },
    ],
  },
];

const text = (content: string) => page.getByText(content, { exact: true });

describe('The areas of the menu', () => {
  let bff: FakeBff;

  const world = (areas: Area[]): void => {
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      areas,
      pages: {
        orders: titled('orders', 'Order overview'),
        areas: titled('areas', 'Area report'),
        customers: titled('customers', 'Customer list'),
        records: titled('records', 'All records'),
      },
    });
    useFakeBackend(bff.handle);
  };

  it('opens a page named areas alongside the area menu', async () => {
    world([{ ...sales, entries: [{ kind: 'page', target: 'areas', label: 'Report' }] }]);
    renderApp(routes, '/areas/sales/pages/areas');
    await expect.element(text('Area report')).toBeVisible();
    await expect.element(text('Report')).toBeVisible();
    expect(bff.callsTo('user/areas').length).toBeGreaterThan(0);
    expect(bff.callsTo('user/pages/areas').length).toBeGreaterThan(0);
  });

  it('shows every area as a tile and opens the one that is chosen', async () => {
    world([sales, dataArea]);
    const app = renderApp(routes, '/areas');

    await expect.element(text('Sales')).toBeVisible();
    await expect.element(text('Data')).toBeVisible();
    await expect
      .element(page.getByText('Open orders · Customers · Approve an order'))
      .toBeVisible();

    await text('Sales').click();

    // The area opens with its first entry.
    await expect.element(text('Order overview')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/sales/pages/orders');
  });

  it('shows a matching area and page label only once on the tile', async () => {
    world([sales, { ...dataArea, label: 'Records' }]);
    const app = renderApp(routes, '/areas');
    await page.getByRole('button', { name: 'Records', exact: true }).click();
    await expect.element(text('All records')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/data/pages/records');
  });

  it('narrows the tiles to what is searched for', async () => {
    world([sales, dataArea]);
    renderApp(routes, '/areas');
    await expect.element(text('Sales')).toBeVisible();

    // An area is found by its name and by what it holds.
    await page.getByRole('textbox').fill('custom');

    await expect.element(text('Sales')).toBeVisible();
    expect(text('Data').query()).toBeNull();
  });

  it('skips the overview when there is one area', async () => {
    world([sales]);
    const app = renderApp(routes, '/areas');

    await expect.element(text('Order overview')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/sales/pages/orders');
  });

  it('leads through an area with its side navigation', async () => {
    world([sales, dataArea]);
    const app = renderApp(routes, '/areas/sales');
    await expect.element(text('Order overview')).toBeVisible();

    await page.getByRole('treeitem', { name: 'Customers' }).click();

    await expect.element(text('Customer list')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/sales/pages/customers');
  });

  it('starts a workflow from an entry', async () => {
    world([sales]);
    const app = renderApp(routes, '/areas/sales');
    await expect.element(text('Order overview')).toBeVisible();

    await page.getByRole('treeitem', { name: 'Approve an order' }).click();
    await page.getByRole('button', { name: 'Start', exact: true }).click();

    await expect.poll(() => bff.callsTo('user/start_workflow')).toHaveLength(1);
    expect(bff.callsTo('user/start_workflow')[0].body).toEqual({ name: 'OrderApproval' });
    // Starting leaves the page that is open where it is.
    expect(app.router.state.location.pathname).toBe('/areas/sales/pages/orders');
  });

  it('asks before it starts a workflow, and starts nothing when the user cancels', async () => {
    world([sales]);
    renderApp(routes, '/areas/sales');
    await expect.element(text('Order overview')).toBeVisible();

    await page.getByRole('treeitem', { name: 'Approve an order' }).click();
    await expect.element(text('Do you want to start this workflow?')).toBeVisible();
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();

    // The question is gone, and nothing was started.
    await expect.element(text('Do you want to start this workflow?')).not.toBeVisible();
    expect(bff.callsTo('user/start_workflow')).toHaveLength(0);
  });

  it('has no list of tasks in an area that is about no workflow', async () => {
    world([sales]);
    renderApp(routes, '/areas/sales');
    await expect.element(text('Order overview')).toBeVisible();

    expect(text('My tasks').query()).toBeNull();
    expect(bff.callsTo('user/workflow_instances_with_tasks/ready')).toHaveLength(0);
  });

  it('keeps a started workflow in the area: listed at the side, its task beside it', async () => {
    world([approvals]);
    const app = renderApp(workplace, '/areas/approvals');
    await expect.element(text('Order overview')).toBeVisible();
    // The tasks are narrowed to the workflows of the area, and there are none yet.
    await expect.element(text('My tasks')).toBeVisible();
    await expect.element(text('No task is waiting for you here.')).toBeVisible();
    expect(bff.callsTo('user/workflow_instances_with_tasks/ready')[0].queryParams).toEqual({
      limit: '100',
      workflow_name: ['OrderApproval'],
    });

    await page.getByRole('treeitem', { name: 'Approve an order' }).click();
    await page.getByRole('button', { name: 'Start', exact: true }).click();

    // The task opens beside the navigation, and the instance is listed.
    await expect.element(page.getByRole('textbox', { name: 'Note' })).toBeVisible();
    expect(app.router.state.location.pathname).toBe(
      '/areas/approvals/instances/inst-started/task-inst-started'
    );
    await expect.element(text('OrderApproval 1').first()).toBeVisible();

    await page.getByRole('textbox', { name: 'Note' }).fill('Please approve');
    await page.getByRole('button', { name: 'Submit' }).click();

    // The user stays in the area, with no task chosen and none left in the list.
    await expect.element(text('No task selected')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/approvals/instances');
    await expect.element(text('No task is waiting for you here.')).toBeVisible();
    await expect.element(page.getByRole('treeitem', { name: 'Open orders' })).toBeVisible();
  });

  it('opens a workflow started from the header in the task view, not in the area', async () => {
    world([approvals]);
    // The start dialog of the header offers a workflow the area is not about.
    useFakeBackend(call =>
      call.url.endsWith('user/workflows')
        ? { data: { workflows: [{ name: 'TravelRequest', title: 'Travel request' }] } }
        : bff.handle(call)
    );
    const app = renderApp(workplace, '/areas/approvals/pages/orders');
    await expect.element(text('Order overview')).toBeVisible();

    await page.getByRole('button', { name: 'Start workflow' }).click();
    await text('Start').click();

    await expect.element(text('Task view')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/tasks/open/inst-started');
  });

  it('opens an area that only starts workflows with its tasks', async () => {
    world([{ ...approvals, entries: approvals.entries.slice(2) }]);
    const app = renderApp(workplace, '/areas/approvals');

    await expect.element(text('No task selected')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/areas/approvals/instances');
  });

  it('says so when an area holds nothing for the user', async () => {
    world([sales]);
    renderApp(routes, '/areas/control');

    await expect
      .element(page.getByText('This area does not exist, or it has nothing for you.'))
      .toBeVisible();
  });
});
