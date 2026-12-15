// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// A page that an extension defines arrives as a list of blocks. The state of the page
// lives in its address: inputs and selections render the page again, the paging of a
// table reloads only its records, and a link with the state leads back to the same view.

import { Outlet, type RouteObject } from 'react-router-dom';
import AreaLayout from '@/pages/areas/AreaLayout';
import TaskContent from '@/pages/tasks/content/TaskContent';
import SingleTask from '@/pages/tasks/content/single-task/SingleTask';
import { WorkflowState } from '@/models/models';
import { DialogStartWorkflow } from '@/utils/fragments/DialogStartWorkflow';
import { page, userEvent } from 'vitest/browser';

import RecordDetail from '@/pages/extension-pages/RecordDetail';
import PageView from '@/pages/extension-pages/PageView';
import type { DataRowsResponse } from '@/models/dataViewer';
import type { AggregateResponse, PageResponse, TaskFormResponse } from '@/models/pages';
import { renderApp, route } from '@/test/app/support/renderApp';
import {
  createFakeBff,
  type FakeBff,
  type FakeBffOptions,
  type FakePage,
} from '@/test/app/support/fakeBff';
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

interface Order {
  id: string;
  title: string;
  status: string;
}

// Twelve orders; with five to a page the table has three pages. Every third is completed.
const allOrders: Order[] = Array.from({ length: 12 }, (_, index) => ({
  id: `order-${String(index + 1).padStart(2, '0')}`,
  title: `Order ${String(index + 1).padStart(2, '0')}`,
  status: index % 3 === 2 ? 'completed' : 'running',
}));

const withStatus = (status: unknown): Order[] =>
  allOrders.filter(order => !status || order.status === status);

const formOf = (order: Order) => ({
  source: 'orders',
  params: {},
  instance: order.id,
  task: `approve-${order.id}`,
});

// Stands in for the page function: a status input, the table of orders and the course
// of the selected order. Like the backend, it hands out a selection only if the table
// delivers that record.
const ordersPage: FakePage = {
  render: (values): PageResponse => {
    const status = ['running', 'completed'].includes(values.status) ? values.status : '';
    const selected = withStatus(status).find(order => order.id === values.orders);
    return {
      name: 'orders',
      title: 'Orders',
      time_zone: 'UTC',
      blocks: [
        {
          type: 'select',
          key: 'status',
          label: 'Status',
          options: [
            { value: '', label: 'All' },
            { value: 'running', label: 'Running' },
            { value: 'completed', label: 'Completed' },
          ],
          value: status,
        },
        {
          type: 'table',
          key: 'orders',
          source: 'orders',
          params: { status: status || null },
          columns: ['title', 'status'],
          selectable: values.view === 'detail' ? 'detail' : true,
          search: true,
          page_size: 5,
          sort: 'title.asc',
          selected: selected?.id ?? null,
        },
        ...(selected
          ? [
              {
                type: 'timeline' as const,
                title: 'Course',
                items: [
                  {
                    title: `Approve ${selected.title}`,
                    subtitle: 'Sales',
                    person: 'Bob Builder',
                    state: 'completed',
                    at: '2026-03-01T09:00:00Z',
                    until: '2026-03-01T11:30:00Z',
                    form: formOf(selected),
                  },
                  {
                    title: `Ship ${selected.title}`,
                    subtitle: 'Warehouse',
                    person: null,
                    state: 'ready',
                    at: '2026-03-01T11:30:00Z',
                    until: null,
                    form: null,
                  },
                ],
              },
              ...(values.show === 'form'
                ? [{ type: 'task_form' as const, title: 'Approval', form: formOf(selected) }]
                : []),
            ]
          : []),
      ],
    };
  },
  form: (instance, task): TaskFormResponse | undefined =>
    task === `approve-${instance}`
      ? {
          task_id: task,
          title: 'Approve order',
          jsonschema: {
            type: 'object',
            properties: {
              comment: { type: 'string', title: 'Comment' },
              receipt: {
                type: 'object',
                title: 'Receipt',
                properties: {
                  datauri: { type: 'string', format: 'data-url' },
                  filename: { type: 'string' },
                  hash: { type: 'string' },
                  id: { type: 'string' },
                  mimetype: { type: 'string' },
                },
              },
            },
          },
          // The shape the backend produces: a layout of rows, then one entry per field.
          uischema: {
            'ui:field': 'layout',
            'ui:layout': { Row_1: ['comment'], Row_2: ['receipt'] },
            'ui:templateMode': 'off',
            comment: { 'ui:description': '', 'ui:path': ['comment'], 'ui:disabled': true },
            receipt: {
              'ui:description': '',
              'ui:path': ['receipt'],
              'ui:disabled': true,
              'ui:field': 'AttachmentSingle',
            },
          },
          data: {
            comment: `Looks fine: ${instance}`,
            receipt: {
              id: 'file-1',
              hash: 'abc123',
              filename: 'receipt.pdf',
              mimetype: 'application/pdf',
            },
          },
        }
      : undefined,
  records: (_source, params, query): DataRowsResponse => {
    const found = withStatus(params.status).filter(
      order => !query.search || order.title.includes(query.search)
    );
    const offset = Number(query.offset ?? 0);
    return {
      ITEMS: found
        .slice(offset, offset + Number(query.limit))
        .map(order => ({ key: order.id, data: { ...order }, actions: [] })),
      COUNT: found.length,
      model: {
        name: 'orders',
        label: 'Orders',
        fields: ['id', 'title', 'status'].map(name => ({
          name,
          label: name === 'title' ? 'Title' : name === 'status' ? 'State' : 'Id',
          type: 'string',
          // The source names one of the two values of the status.
          values: name === 'status' ? { running: 'In progress' } : null,
          nullable: true,
          primary_key: name === 'id',
          virtual: false,
          sortable: true,
          filterable: true,
        })),
      },
    };
  },
};

const routes = [route('/pages/:pageName', <PageView />)];
const withStartDialog = (children: RouteObject[]): RouteObject[] => [
  {
    element: (
      <>
        <DialogStartWorkflow />
        <Outlet />
      </>
    ),
    children,
  },
];
const text = (content: string) => page.getByText(content, { exact: true });

describe('A page that an extension defines', () => {
  let bff: FakeBff;
  const renders = () => bff.callsTo('user/pages/orders');
  const recordRequests = () => bff.callsTo('user/pages/orders/sources/orders/records');

  beforeEach(() => {
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: { orders: ordersPage },
    });
    useFakeBackend(bff.handle);
  });

  it('shows the blocks of the page and the records of its table', async () => {
    renderApp(routes, '/pages/orders');

    await expect.element(text('Orders')).toBeVisible();
    await expect.element(text('Order 01')).toBeVisible();
    await expect.element(text('Order 05')).toBeVisible();
    expect(text('Order 06').query()).toBeNull();
    // The table shows the columns the page names, labelled by the source.
    await expect.element(text('Title')).toBeVisible();
    await expect.element(text('State')).toBeVisible();
    expect(text('Id').query()).toBeNull();
    // A value shows under the name its field gives it, and as it is where it has none.
    await expect.element(text('In progress').first()).toBeVisible();
    await expect.element(text('completed')).toBeVisible();
    expect(text('running').query()).toBeNull();
    // Without a date input or a chart over time, the page names no time zone.
    expect(page.getByText(/time zone/).query()).toBeNull();

    expect(renders()).toHaveLength(1);
    expect(renders()[0].queryParams).toEqual({});
    // The table asks with the parameters and the order the page gave it.
    expect(recordRequests()[0].queryParams).toEqual({
      params: '{"status":null}',
      limit: '5',
      sort: 'title.asc',
    });
  });

  it('opens a link with the state of the page in the same view', async () => {
    renderApp(routes, '/pages/orders?status=running&orders=order-08&orders.offset=5');

    // The second page of the running orders, with the course of the selected one.
    await expect.element(text('Order 08')).toBeVisible();
    expect(text('Order 01').query()).toBeNull();
    // The table marks the selected row with an attribute of its own; it sets no ARIA state.
    await expect.element(page.getByCss('[data-is-selected]')).toHaveTextContent('Order 08');
    await expect.element(text('Course')).toBeVisible();
    await expect.element(text('Approve Order 08')).toBeVisible();
    await expect.element(page.getByText('Completed · Sales · Bob Builder')).toBeVisible();
    await expect.element(page.getByText('(2 hr 30 min)')).toBeVisible();

    // What belongs to the table does not reach the page function.
    expect(renders()[0].queryParams).toEqual({ status: 'running', orders: 'order-08' });
    expect(recordRequests()[0].queryParams).toEqual({
      params: '{"status":"running"}',
      limit: '5',
      offset: '5',
      sort: 'title.asc',
    });
  });

  it('opens the records of a data model with their versions, files and export through the page', async () => {
    await page.viewport(1280, 900);
    const stock: FakePage = {
      act: (key, action) => (key === 'r1' && action === 'move' ? 'moved-instance' : undefined),
      render: () => ({
        name: 'stock',
        title: 'Stock',
        time_zone: 'UTC',
        blocks: [
          {
            type: 'table',
            key: 'items',
            source: 'stock',
            // The parameters of the source go along to the export, the files and the record.
            params: { site: 'north' },
            selectable: true,
            search: false,
            page_size: 20,
            columns: null,
            sort: null,
            selected: null,
            export: true,
          },
        ],
      }),
      versions: (source, id) =>
        source === 'stock' && id === 'r1'
          ? {
              model: { name: 'Stock', fields: [] },
              versions: [1, 3].map(version => ({
                data: { version, title: 'Warehouse item' },
                created_at: `2026-01-0${version}T10:00:00Z`,
                action: version === 1 ? 'CREATE' : 'UPDATE',
              })),
              actions: [{ key: 'move', label: 'Move stock', target: 'MoveStock' }],
            }
          : undefined,
      records: () => ({
        data_model: 'Stock',
        COUNT: 1,
        ITEMS: [
          {
            key: 'r1',
            actions: [],
            data: { id: 'r1', version: 3, receipt: [{ filename: 'receipt.pdf', hash: 'hash1' }] },
          },
        ],
        model: {
          name: 'Stock',
          fields: [
            {
              name: 'receipt',
              label: 'Receipt',
              type: 'file',
              nullable: true,
              primary_key: false,
              virtual: true,
              sortable: false,
              filterable: false,
            },
          ],
        },
      }),
    };
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: { stock },
    });
    useFakeBackend(bff.handle);
    const app = renderApp(
      withStartDialog([
        route('/areas/:areaId/pages/:pageName', <PageView />),
        route('/areas/:areaId/pages/:pageName/records/:sourceName/:recordId', <RecordDetail />),
        route('/areas/:areaId/instances/:workflowId', <div>Opened workflow</div>),
      ]),
      '/areas/sales/pages/stock?items.search=paper&items.offset=20'
    );
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    try {
      await page.getByRole('button', { name: 'Export CSV' }).click();
      // The search of the table goes along; the page of the table does not.
      expect(open).toHaveBeenCalledWith(
        'http://localhost/api/wfe/bff/user/pages/stock/sources/stock/export.csv?params=%7B%22site%22%3A%22north%22%7D&search=paper'
      );
    } finally {
      open.mockRestore();
    }

    await expect
      .element(page.getByRole('link', { name: 'receipt.pdf' }))
      .toHaveAttribute(
        'href',
        'http://localhost/api/wfe/bff/user/pages/stock/sources/stock/records/r1/versions/3/attachments/hash1?params=%7B%22site%22%3A%22north%22%7D'
      );
    await page
      .getByCss(
        'a[href="/areas/sales/pages/stock/records/stock/r1?params=%7B%22site%22%3A%22north%22%7D"]'
      )
      .click();
    await expect.element(text('Stock: Warehouse item')).toBeVisible();
    await expect.element(page.getByRole('button', { name: 'Move stock' })).toBeVisible();
    await page.getByRole('button', { name: 'History' }).click();
    await expect.element(text('Current')).toBeVisible();
    await text('Created').click();
    await expect.element(text('Back to current version')).toBeVisible();
    expect(page.getByRole('button', { name: 'Move stock' }).query()).toBeNull();
    await text('Back to current version').click();
    await expect.element(page.getByRole('button', { name: 'Move stock' })).toBeVisible();
    await page.getByRole('button', { name: 'Move stock' }).click();
    await page.getByRole('button', { name: 'Start', exact: true }).click();
    await expect
      .poll(() => app.router.state.location.pathname)
      .toBe('/areas/sales/instances/moved-instance');
    expect(bff.callsTo('user/pages/stock/sources/stock/actions/move')).toEqual([
      expect.objectContaining({ body: { key: 'r1' }, queryParams: { params: '{"site":"north"}' } }),
    ]);
  });

  it('shows the earlier versions of a record in its block, without a change of the address', async () => {
    await page.viewport(1280, 900);
    const stock: FakePage = {
      render: () => ({
        name: 'stock',
        title: 'Stock',
        time_zone: 'UTC',
        blocks: [
          { type: 'current_record', source: 'stock', record: 'r1', params: {}, fields: null },
        ],
      }),
      records: () => ({ COUNT: 0, ITEMS: [], model: { name: 'Stock', fields: [] } }),
      versions: () => ({
        model: {
          name: 'Stock',
          fields: [
            {
              name: 'place',
              label: 'Place',
              type: 'string',
              nullable: true,
              primary_key: false,
              virtual: false,
              sortable: true,
              filterable: true,
            },
          ],
        },
        versions: [
          ['Shelf A', 'CREATE'],
          ['Shelf B', 'UPDATE'],
        ].map(([place, action], index) => ({
          data: { version: index + 1, title: 'Warehouse item', place },
          created_at: `2026-01-0${index + 1}T10:00:00Z`,
          action,
        })),
        actions: [{ key: 'move', label: 'Move stock', target: 'MoveStock' }],
      }),
    };
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: { stock },
    });
    useFakeBackend(bff.handle);
    const app = renderApp(routes, '/pages/stock?view=detail');

    await expect.element(text('Shelf B')).toBeVisible();
    await page.getByRole('button', { name: 'History' }).click();
    await text('Created').click();

    // The earlier version is read only, and the page keeps its address.
    await expect.element(text('Shelf A')).toBeVisible();
    expect(page.getByRole('button', { name: 'Move stock' }).query()).toBeNull();
    expect(app.router.state.location.search).toBe('?view=detail');
    await text('Back to current version').click();
    await expect.element(text('Shelf B')).toBeVisible();
    await expect.element(page.getByRole('button', { name: 'Move stock' })).toBeVisible();
  });

  it('pages through the table without rendering the page again', async () => {
    const app = renderApp(routes, '/pages/orders');
    await expect.element(text('Order 01')).toBeVisible();

    await page.getByRole('button', { name: 'Page 2', exact: true }).click();

    await expect.element(text('Order 06')).toBeVisible();
    expect(text('Order 01').query()).toBeNull();
    expect(app.router.state.location.search).toBe('?orders.offset=5');
    expect(recordRequests().at(-1)?.queryParams).toMatchObject({ offset: '5' });
    expect(renders()).toHaveLength(1);
  });

  it('shows the records in the order they arrive in, also by a field it does not show', async () => {
    const original = ordersPage.render;
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: {
        orders: {
          ...ordersPage,
          // The page asks for the newest order first; the table does not show the id.
          render: values => {
            const rendered = original(values);
            return {
              ...rendered,
              blocks: rendered.blocks.map(block =>
                block.type === 'table' ? { ...block, sort: 'id.desc' } : block
              ),
            };
          },
          // The source sorts: downwards, it delivers its page the other way round.
          records: (source, params, query) => {
            const answer = ordersPage.records(source, params, query);
            return query.sort?.endsWith('.desc')
              ? { ...answer, ITEMS: [...answer.ITEMS].reverse() }
              : answer;
          },
        },
      },
    });
    useFakeBackend(bff.handle);
    const app = renderApp(routes, '/pages/orders');
    const shown = () =>
      page
        .getByText(/^Order \d\d$/)
        .elements()
        .map(order => order.textContent);
    const descending = ['Order 05', 'Order 04', 'Order 03', 'Order 02', 'Order 01'];

    await expect.poll(shown).toEqual(descending);

    // A column that shows asks the source for its order and marks it in its header.
    await page.getByRole('columnheader', { name: 'Title' }).click();
    await text('Sort Ascending').click();
    await expect.poll(shown).toEqual([...descending].reverse());
    await page.getByRole('columnheader', { name: 'Title' }).click();
    await text('Sort Descending').click();

    await expect.poll(() => recordRequests().at(-1)?.queryParams?.sort).toBe('title.desc');
    await expect.poll(shown).toEqual(descending);
    expect(app.router.state.location.search).toBe('?orders.sort=title.desc');
    expect(
      page
        .getByRole('columnheader', { name: 'Title' })
        .element()
        .querySelector('span > [name="sort-descending"]')
    ).not.toBeNull();
  });

  it('renders the page again when an input changes, and starts its tables over', async () => {
    const app = renderApp(routes, '/pages/orders?orders.offset=5');
    await expect.element(text('Order 06')).toBeVisible();

    await page.getByRole('combobox', { name: 'Status' }).click();
    await page.getByRole('listitem', { name: 'Completed', exact: true }).click();

    // The completed orders fit on one page; the old second page would be empty.
    await expect.element(text('Order 03')).toBeVisible();
    await expect.element(text('Order 12')).toBeVisible();
    expect(text('Order 07').query()).toBeNull();
    expect(app.router.state.location.search).toBe('?status=completed');
    expect(renders().at(-1)?.queryParams).toEqual({ status: 'completed' });
    expect(recordRequests().at(-1)?.queryParams).toEqual({
      params: '{"status":"completed"}',
      limit: '5',
      sort: 'title.asc',
    });
  });

  it('selects a record through the address and shows what the page makes of it', async () => {
    const app = renderApp(routes, '/pages/orders');
    await expect.element(text('Order 02')).toBeVisible();
    expect(text('Course').query()).toBeNull();

    await text('Order 02').click();

    await expect.element(text('Approve Order 02')).toBeVisible();
    expect(app.router.state.location.search).toBe('?orders=order-02');
    expect(renders().at(-1)?.queryParams).toEqual({ orders: 'order-02' });
    // The records did not change, so the table did not ask again.
    expect(recordRequests()).toHaveLength(1);
  });

  it('opens a row as a detail view and returns to the filtered list', async () => {
    // The second page of the running orders, in an order the user chose.
    const list = '?view=detail&status=running&orders.sort=title.desc&orders.offset=5';
    const app = renderApp(routes, `/pages/orders${list}`);
    const row = page.getByRole('row', { name: /Order 08/ });
    await row.getByRole('link').click();
    await expect.element(text('Approve Order 08')).toBeVisible();
    expect(row.query()).toBeNull();
    expect(app.router.state.location.search).toContain('orders=order-08');
    await page.getByRole('link', { name: 'Back to list' }).click();
    await expect.element(row).toBeVisible();
    // The list is on the page and in the order it was left in.
    expect(text('Order 01').query()).toBeNull();
    expect(app.router.state.location.search).toBe(list);
    expect(recordRequests().at(-1)?.queryParams).toEqual({
      params: '{"status":"running"}',
      limit: '5',
      offset: '5',
      sort: 'title.desc',
    });
    await text('Order 08').click();
    await expect.element(text('Approve Order 08')).toBeVisible();
    await app.router.navigate(-1);
    await expect.element(row).toBeVisible();
    expect(app.router.state.location.search).toBe(list);
  });

  it('opens the form that was submitted in a completed task', async () => {
    renderApp(routes, '/pages/orders?orders=order-02');
    await expect.element(text('Approve Order 02')).toBeVisible();
    // Only the completed task has a form to show.
    expect(page.getByText('Show form').elements()).toHaveLength(1);

    await page.getByText('Show form').click();

    await expect.element(page.getByRole('dialog')).toBeVisible();
    await expect.element(page.getByLabelText('Comment')).toHaveValue('Looks fine: order-02');
    await expect.element(page.getByLabelText('Comment')).toBeDisabled();
    expect(
      bff.callsTo('user/pages/orders/sources/orders/instances/order-02/tasks/approve-order-02/form')
    ).toHaveLength(1);
  });

  it('downloads a file of that form through the page', async () => {
    const opened = vi.spyOn(window, 'open').mockReturnValue(null);
    renderApp(routes, '/pages/orders?orders=order-02&show=form');
    await expect.element(text('Approval')).toBeVisible();
    await expect.element(text('receipt.pdf')).toBeVisible();

    await page.getByCss('[name="download"]').click();

    expect(opened).toHaveBeenCalledWith(
      expect.stringMatching(
        /wfe\/bff\/user\/pages\/orders\/sources\/orders\/instances\/order-02\/tasks\/approve-order-02\/attachments\/abc123\?params=%7B%7D$/
      )
    );
    opened.mockRestore();
  });

  it('says so when a form cannot be shown', async () => {
    const withoutForms: FakePage = { ...ordersPage, form: () => undefined };
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: { orders: withoutForms },
    });
    useFakeBackend(bff.handle);

    renderApp(routes, '/pages/orders?orders=order-02&show=form');

    await expect.element(page.getByText('The form cannot be shown.')).toBeVisible();
    // The rest of the page is there all the same.
    await expect.element(text('Approve Order 02')).toBeVisible();
  });

  describe('with records that offer follow-up workflows', () => {
    // Running orders can be shipped; the page also offers to start a new order.
    const acting: FakePage = {
      ...ordersPage,
      render: values => {
        const rendered = ordersPage.render(values);
        return {
          ...rendered,
          blocks: [
            ...rendered.blocks,
            { type: 'start_workflow', workflow: 'OrderApproval', label: 'New order' },
          ],
        };
      },
      records: (source, params, query) => {
        const found = ordersPage.records(source, params, query);
        return {
          ...found,
          model: { ...found.model, has_actions: true },
          ITEMS: found.ITEMS.map(item => ({
            ...item,
            actions:
              item.data.status === 'running'
                ? [{ key: 'ship', label: 'Ship', target: 'Shipping' }]
                : [],
          })),
        };
      },
      // The view of a record offers what its row offers.
      versions: (_source, id) => ({
        model: { name: 'orders', fields: [] },
        versions: [{ data: { version: 1, title: id }, created_at: null, action: null }],
        actions: [{ key: 'ship', label: 'Ship', target: 'Shipping' }],
      }),
      act: (key, action) => (action === 'ship' ? `shipping-of-${key}` : undefined),
    };

    beforeEach(() => {
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: { orders: acting },
      });
      useFakeBackend(bff.handle);
    });

    it('refreshes the area task list after a record starts a workflow in that area', async () => {
      const instances: FakeBffOptions['instances'] = [];
      const tasks: FakeBffOptions['tasks'] = [];
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances,
        tasks,
        areas: [
          {
            id: 'sales',
            label: 'Sales',
            workflows: ['Shipping'],
            entries: [{ kind: 'page', target: 'orders', label: 'Open orders' }],
          },
        ],
        pages: {
          orders: {
            ...acting,
            act: (key, action) => {
              if (action !== 'ship') return undefined;
              const id = `shipping-of-${key}`;
              instances.push({ id, name: 'Shipping', title: 'Shipping for order 01' });
              tasks.push({
                id: 'task-shipping',
                title: 'Dispatch',
                instanceId: id,
                assignedUserId: user.id,
              });
              return id;
            },
          },
        },
      });
      useFakeBackend(bff.handle);
      const app = renderApp(
        withStartDialog([
          {
            path: '/areas/:areaId',
            element: <AreaLayout />,
            children: [
              { path: 'pages/:pageName', element: <PageView /> },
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
        ]),
        '/areas/sales/pages/orders'
      );
      await expect.element(text('No task is waiting for you here.')).toBeVisible();
      await page.getByRole('button', { name: 'Ship', exact: true }).first().click();
      await page.getByRole('button', { name: 'Start', exact: true }).click();
      await expect.element(page.getByRole('textbox', { name: 'Note' })).toBeVisible();
      expect(app.router.state.location.pathname).toBe(
        '/areas/sales/instances/shipping-of-order-01/task-shipping'
      );
      await expect
        .poll(() => bff.callsTo('user/workflow_instances_with_tasks/ready').length)
        .toBeGreaterThan(1);
      await expect.element(text('Shipping for order 01').first()).toBeVisible();
      expect(text('No task is waiting for you here.').query()).toBeNull();
    });

    it('starts the follow-up workflow of a record after a confirmation', async () => {
      const app = renderApp(
        withStartDialog([...routes, route('/tasks/open/:id', <div>Opened workflow</div>)]),
        '/pages/orders'
      );
      await expect.element(text('Order 01')).toBeVisible();
      // Orders 01, 02, 04 and 05 are running; the completed order 03 offers nothing.
      expect(page.getByRole('button', { name: 'Ship', exact: true }).elements()).toHaveLength(4);

      await page.getByRole('button', { name: 'Ship', exact: true }).first().click();
      await expect
        .element(page.getByText('Start the follow-up workflow "Ship" for this record?'))
        .toBeVisible();
      await page.getByRole('button', { name: 'Start', exact: true }).click();

      await expect
        .poll(() => app.router.state.location.pathname)
        .toBe('/tasks/open/shipping-of-order-01');
      expect(bff.callsTo('user/pages/orders/sources/orders/actions/ship')).toEqual([
        expect.objectContaining({
          method: 'POST',
          body: { key: 'order-01' },
          queryParams: { params: '{"status":null}' },
        }),
      ]);
    });

    it.each([
      ['a row of the table', '/pages/orders'],
      ['the view of a record', '/pages/orders/records/orders/order-01'],
    ])(
      'asks again after the confirmation was closed, and starts one workflow on a double click, from %s',
      async (_view, path) => {
        // The start is not answered before the second click.
        let answer = (): void => {};
        const answered = new Promise<void>(resolve => {
          answer = resolve;
        });
        useFakeBackend(async call => {
          const result = bff.handle(call);
          if (call.url.endsWith('/actions/ship')) await answered;
          return result;
        });
        renderApp(
          [...routes, route('/pages/:pageName/records/:sourceName/:recordId', <RecordDetail />)],
          path
        );
        const ship = page.getByRole('button', { name: 'Ship', exact: true }).first();
        const question = page.getByText('Start the follow-up workflow "Ship" for this record?');
        const starts = () => bff.callsTo('user/pages/orders/sources/orders/actions/ship');

        await ship.click();
        await expect.element(question).toBeVisible();
        await page.getByRole('button', { name: 'Cancel', exact: true }).click();
        await expect.element(question).not.toBeInTheDocument();

        await ship.click();
        await expect.element(question).toBeVisible();
        await userEvent.keyboard('{Escape}');
        await expect.element(question).not.toBeInTheDocument();
        expect(starts()).toHaveLength(0);

        await ship.click();
        await expect.element(question).toBeVisible();
        await page.getByRole('button', { name: 'Start', exact: true }).dblClick();

        expect(starts()).toHaveLength(1);
        answer();
      }
    );

    it('starts a workflow with the button of the page', async () => {
      renderApp(routes, '/pages/orders');
      await expect.element(text('Order 01')).toBeVisible();

      await page.getByRole('button', { name: 'New order', exact: true }).click();

      await expect.poll(() => bff.callsTo('user/start_workflow')).toHaveLength(1);
      expect(bff.callsTo('user/start_workflow')[0].body).toEqual({ name: 'OrderApproval' });
    });

    it('starts one workflow when the button of the page is clicked twice', async () => {
      // The start is not answered before the second click.
      let answer = (): void => {};
      const answered = new Promise<void>(resolve => {
        answer = resolve;
      });
      useFakeBackend(async call => {
        const result = bff.handle(call);
        if (call.url.endsWith('user/start_workflow')) await answered;
        return result;
      });
      renderApp(routes, '/pages/orders');
      await expect.element(text('Order 01')).toBeVisible();

      await page.getByRole('button', { name: 'New order', exact: true }).dblClick();

      expect(bff.callsTo('user/start_workflow')).toHaveLength(1);
      answer();
    });
  });

  describe('with a text, a day and a checkbox as inputs', () => {
    // The page narrows its table by the text; the day comes back as the page understood it.
    // The checkbox is on until the address says otherwise.
    const filtering: FakePage = {
      ...ordersPage,
      render: values => ({
        name: 'orders',
        title: 'Orders',
        time_zone: 'Europe/Berlin',
        blocks: [
          { type: 'text', key: 'name', label: 'Name', value: values.name ?? '', max_length: 20 },
          { type: 'date', key: 'since', label: 'Since', value: values.since || null },
          { type: 'checkbox', key: 'mine', label: 'Only mine', value: values.mine !== 'false' },
          {
            type: 'table',
            key: 'orders',
            source: 'orders',
            params: { name: values.name ?? '' },
            columns: ['title'],
            selectable: false,
            search: false,
            page_size: 5,
            sort: null,
            selected: null,
          },
        ],
      }),
      records: (source, params, query) =>
        ordersPage.records(source, {}, { ...query, search: String(params.name) }),
    };

    beforeEach(() => {
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: { orders: filtering },
      });
      useFakeBackend(bff.handle);
    });

    it('renders the page again with the text that was entered', async () => {
      const app = renderApp(routes, '/pages/orders?since=2026-03-01&orders.offset=5');
      await expect.element(text('Order 06')).toBeVisible();

      await page.getByLabelText('Name').fill('Order 1');
      await userEvent.keyboard('{Enter}');

      // The table starts over with what the text leaves.
      await expect.element(text('Order 12')).toBeVisible();
      expect(text('Order 06').query()).toBeNull();
      expect(app.router.state.location.search).toBe('?since=2026-03-01&name=Order+1');
      expect(renders().at(-1)?.queryParams).toEqual({ since: '2026-03-01', name: 'Order 1' });
    });

    it('renders the page again with the day that was chosen', async () => {
      const app = renderApp(routes, '/pages/orders?since=2026-03-01');
      await expect.element(page.getByLabelText('Since')).toHaveValue('2026-03-01');
      await expect.element(text('Days are counted in the time zone Europe/Berlin.')).toBeVisible();

      await page.getByLabelText('Since').fill('2026-04-15');
      await userEvent.keyboard('{Enter}');
      await expect.poll(() => app.router.state.location.search).toBe('?since=2026-04-15');

      // What is no day is not passed on.
      await page.getByLabelText('Since').fill('soon');
      await userEvent.keyboard('{Enter}');
      // No day at all is a choice of its own, unlike a day that was never chosen.
      await page.getByLabelText('Since').fill('');
      await userEvent.keyboard('{Enter}');

      await expect.poll(() => app.router.state.location.search).toBe('?since=');
      expect(renders().map(call => call.queryParams)).toEqual([
        { since: '2026-03-01' },
        { since: '2026-04-15' },
        { since: '' },
      ]);
    });

    it('renders the page again with the checkbox as it was set', async () => {
      const app = renderApp(routes, '/pages/orders?orders.offset=5');
      const mine = page.getByRole('checkbox', { name: 'Only mine' });
      await expect.element(mine).toBeChecked();

      // Off is written out too, because the page has it on by default.
      await mine.click();
      await expect.poll(() => app.router.state.location.search).toBe('?mine=false');
      await expect.element(mine).not.toBeChecked();

      await mine.click();
      await expect.poll(() => app.router.state.location.search).toBe('?mine=true');
      await expect.element(mine).toBeChecked();
      expect(renders().map(call => call.queryParams)).toEqual([
        {},
        { mine: 'false' },
        { mine: 'true' },
      ]);
    });
  });

  describe('with figures, charts and tabs', () => {
    const number = (value: number | null): AggregateResponse => ({
      groups: [{ group: null, value }],
      more: false,
      value_type: 'number',
      value_format: null,
      group_type: null,
    });
    const euros: Pick<AggregateResponse, 'value_type' | 'value_format'> = {
      value_type: 'decimal',
      value_format: 'currency:EUR',
    };
    const figures: PageResponse['blocks'] = [
      {
        type: 'key_figure',
        label: 'All orders',
        source: 'orders',
        params: {},
        measure: 'count',
        field: null,
      },
      {
        type: 'key_figure',
        label: 'Volume',
        source: 'orders',
        params: {},
        measure: 'sum',
        field: 'amount',
      },
      {
        type: 'key_figure',
        label: 'Typical order',
        source: 'orders',
        params: {},
        measure: 'avg',
        field: 'amount',
      },
      {
        type: 'key_figure',
        label: 'Returns',
        source: 'returns',
        params: {},
        measure: 'count',
        field: null,
      },
      { type: 'heading', text: 'This year' },
      {
        type: 'columns',
        widths: [1, 2],
        columns: [
          [
            {
              type: 'chart',
              title: 'Volume by status',
              kind: 'bar',
              source: 'orders',
              params: {},
              measure: 'sum',
              field: 'amount',
              group_by: 'status',
              bucket: null,
            },
          ],
          [
            {
              type: 'chart',
              title: 'Orders per month',
              kind: 'line',
              source: 'orders',
              params: {},
              measure: 'count',
              field: null,
              group_by: 'created_at',
              bucket: 'month',
            },
          ],
        ],
      },
    ];
    // The first tab holds what is counted, the second the orders themselves.
    const dashboard: FakePage = {
      ...ordersPage,
      render: values => ({
        name: 'orders',
        title: 'Orders',
        time_zone: 'UTC',
        blocks: [
          {
            type: 'tabs',
            key: 'view',
            options: [
              { value: 'figures', label: 'Figures' },
              { value: 'list', label: 'List' },
            ],
            value: values.view === 'list' ? 'list' : 'figures',
          },
          ...(values.view === 'list' ? ordersPage.render(values).blocks : figures),
        ],
      }),
      aggregate: (source, _params, query) => {
        if (source === 'returns') throw new Error('The source fails');
        if (query.bucket) {
          return {
            ...number(null),
            groups: [
              { group: '2026-01', value: 2 },
              { group: '2026-02', value: 5 },
              { group: '2026-03', value: 0 },
            ],
            more: true,
          };
        }
        if (query.group_by) {
          return {
            groups: [
              { group: 'running', value: 900 },
              { group: null, value: 334.5 },
              { group: 'refunded', value: -100 },
            ],
            more: false,
            group_type: 'string',
            ...euros,
          };
        }
        if (query.measure === 'sum') return { ...number(1234.5), ...euros };
        // No order to average yet.
        return query.measure === 'avg' ? { ...number(null), ...euros } : number(12);
      },
    };
    const aggregates = () =>
      bff.callsTo('user/pages/orders/sources/orders/aggregate').map(call => call.queryParams);

    beforeEach(() => {
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: { orders: dashboard },
      });
      useFakeBackend(bff.handle);
    });

    it('shows what the key figures count, written as their field is', async () => {
      renderApp(routes, '/pages/orders');

      await expect.element(text('All orders')).toBeVisible();
      await expect.element(text('12')).toBeVisible();
      await expect.element(text('€1,234.50')).toBeVisible();
      // The average of nothing is unknown, and a figure that fails says so.
      await expect.element(text('–')).toBeVisible();
      await expect.element(text('Could not be loaded')).toBeVisible();
      expect(aggregates()).toContainEqual({ params: '{}', measure: 'count' });
      expect(aggregates()).toContainEqual({ params: '{}', measure: 'sum', field: 'amount' });
    });

    it('draws the groups of a field as bars with their values', async () => {
      renderApp(routes, '/pages/orders');

      const bars = page.getByRole('table', { name: 'Volume by status' });
      await expect.element(bars.getByRole('row', { name: 'running €900.00' })).toBeVisible();
      // The records without a value form a group of their own.
      await expect.element(bars.getByRole('row', { name: 'No value €334.50' })).toBeVisible();
      const barDimensions = (row: string) => {
        const bar = bars
          .getByRole('row', { name: row })
          .element()
          .querySelector<HTMLElement>('td [style*="width"]');
        return [bar?.style.left, bar?.style.width];
      };
      expect(barDimensions('refunded')).toEqual(['0%', '10%']);
      expect(barDimensions('running €900.00')).toEqual(['10%', '90%']);
      expect(aggregates()).toContainEqual({
        params: '{}',
        measure: 'sum',
        field: 'amount',
        group_by: 'status',
      });
    });

    it('draws spans of time as a chart that tells the value pointed at', async () => {
      renderApp(routes, '/pages/orders');

      const chart = page.getByRole('figure', { name: 'Orders per month' });
      // The values are there for who cannot see or point at the drawing.
      await expect.element(chart.getByRole('row', { name: 'February 2026 5' })).toBeInTheDocument();
      await expect.element(text('Only the most recent period is shown.')).toBeVisible();

      await chart.hover();

      // The pointer is over the middle of the three months.
      await expect.element(chart.getByText('February 2026').first()).toBeVisible();
      expect(aggregates()).toContainEqual({
        params: '{}',
        measure: 'count',
        group_by: 'created_at',
        bucket: 'month',
      });
    });

    it('shows no number of another figure after a tab change', async () => {
      // Each tab holds one key figure, in the same place.
      const figure = (label: string, source: string): PageResponse['blocks'][number] => ({
        type: 'key_figure',
        label,
        source,
        params: {},
        measure: 'count',
        field: null,
      });
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: {
          orders: {
            ...ordersPage,
            render: values => ({
              name: 'orders',
              title: 'Orders',
              time_zone: 'UTC',
              blocks: [
                {
                  type: 'tabs',
                  key: 'view',
                  options: [
                    { value: 'orders', label: 'Ordered' },
                    { value: 'returns', label: 'Returned' },
                  ],
                  value: values.view === 'returns' ? 'returns' : 'orders',
                },
                values.view === 'returns'
                  ? figure('All returns', 'returns')
                  : figure('All orders', 'orders'),
              ],
            }),
            aggregate: source => number(source === 'returns' ? 3 : 12),
          },
        },
      });
      // The returns are not counted before the test has looked at the page.
      let count = (): void => {};
      const counted = new Promise<void>(resolve => {
        count = resolve;
      });
      useFakeBackend(async call => {
        if (call.url.includes('/sources/returns/')) await counted;
        return bff.handle(call);
      });
      renderApp(routes, '/pages/orders');
      await expect.element(text('12')).toBeVisible();

      await page.getByRole('tab', { name: 'Returned' }).click();

      await expect.element(text('All returns')).toBeVisible();
      expect(text('12').query()).toBeNull();
      count();
      await expect.element(text('3')).toBeVisible();
    });

    it('keeps the number of a figure, dimmed, while its parameters change', async () => {
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: {
          orders: {
            ...ordersPage,
            render: values => ({
              name: 'orders',
              title: 'Orders',
              time_zone: 'UTC',
              blocks: [
                {
                  type: 'key_figure',
                  label: 'All orders',
                  source: 'orders',
                  params: { year: values.year ?? '2026' },
                  measure: 'count',
                  field: null,
                },
              ],
            }),
            aggregate: (_source, params) => number(params.year === '2025' ? 7 : 12),
          },
        },
      });
      // The orders of 2025 are not counted before the test has looked at the page.
      let count = (): void => {};
      const counted = new Promise<void>(resolve => {
        count = resolve;
      });
      useFakeBackend(async call => {
        if (call.queryParams?.params === '{"year":"2025"}') await counted;
        return bff.handle(call);
      });
      const app = renderApp(routes, '/pages/orders');
      await expect.element(text('12')).toBeVisible();

      await app.navigate('/pages/orders?year=2025');

      await expect.element(text('12')).toHaveClass('opacity-50');
      count();
      await expect.element(text('7')).toBeVisible();
    });

    it('says so on a figure and a chart whose numbers are still being brought up to date', async () => {
      const sum = { source: 'orders', params: {}, measure: 'sum', field: 'amount' };
      const count = { source: 'orders', params: {}, measure: 'count', field: null };
      const byStatus = { kind: 'bar' as const, group_by: 'status', bucket: null };
      bff = createFakeBff({
        currentUser: user,
        users: [user],
        instances: [],
        tasks: [],
        pages: {
          orders: {
            ...ordersPage,
            render: () => ({
              name: 'orders',
              title: 'Orders',
              time_zone: 'UTC',
              blocks: [
                { type: 'key_figure', label: 'Volume', ...sum },
                { type: 'key_figure', label: 'All orders', ...count },
                { type: 'key_figure', label: 'Typical order', ...sum, measure: 'avg' },
                { type: 'chart', title: 'Volume by status', ...sum, ...byStatus },
                { type: 'chart', title: 'Orders by status', ...count, ...byStatus },
              ],
            }),
            // The sums are behind, the counts are not, and the average does not say.
            aggregate: (_source, _params, { measure }) => ({
              ...number(measure === 'sum' ? 900 : measure === 'avg' ? 75 : 12),
              ...(measure !== 'avg' && {
                projections: [
                  { name: 'order_facts', status: measure === 'sum' ? 'updating' : 'up_to_date' },
                ],
              }),
            }),
          },
        },
      });
      useFakeBackend(bff.handle);
      renderApp(routes, '/pages/orders');
      // All that a figure or a chart shows, from its label on.
      const shown = (label: string) => () => text(label).query()?.parentElement?.textContent;

      await expect.poll(shown('Volume')).toBe('Volume900Being updated');
      await expect.poll(shown('All orders')).toBe('All orders12');
      await expect.poll(shown('Typical order')).toBe('Typical order75');
      await expect.poll(shown('Volume by status')).toBe('Volume by statusBeing updatedNo value900');
      await expect.poll(shown('Orders by status')).toBe('Orders by statusNo value12');
    });

    it('renders the page again with the tab that was chosen', async () => {
      const app = renderApp(routes, '/pages/orders');
      await expect.element(text('This year')).toBeVisible();

      await page.getByRole('tab', { name: 'List' }).click();

      await expect.element(text('Order 01')).toBeVisible();
      expect(text('This year').query()).toBeNull();
      expect(app.router.state.location.search).toBe('?view=list');
      expect(renders().at(-1)?.queryParams).toEqual({ view: 'list' });
    });
  });

  it('says so while what the table shows is still being brought up to date', async () => {
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: {
        orders: {
          ...ordersPage,
          records: (source, params, query) => ({
            ...ordersPage.records(source, params, query),
            projections: [
              { name: 'order_facts', status: 'up_to_date' },
              { name: 'order_steps', status: query.search ? 'up_to_date' : 'updating' },
            ],
          }),
        },
      },
    });
    useFakeBackend(bff.handle);
    renderApp(routes, '/pages/orders');
    const note = page.getByText('The data is being updated.');

    await expect.element(text('Order 01')).toBeVisible();
    await expect.element(note).toBeVisible();

    // What the source reads has caught up by the next request.
    await page.getByRole('textbox').first().fill('Order 1');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expect.element(text('Order 10')).toBeVisible();
    expect(note.query()).toBeNull();
  });

  it('searches within the table', async () => {
    const app = renderApp(routes, '/pages/orders');
    await expect.element(text('Order 01')).toBeVisible();

    await page.getByRole('textbox').first().fill('Order 1');
    await page.getByRole('button', { name: 'Search', exact: true }).click();

    await expect.element(text('Order 10')).toBeVisible();
    expect(text('Order 01').query()).toBeNull();
    expect(app.router.state.location.search).toBe('?orders.search=Order+1');
    expect(renders()).toHaveLength(1);
  });

  it('empties the search field when the address drops the search', async () => {
    const app = renderApp(routes, '/pages/orders');
    await expect.element(text('Order 01')).toBeVisible();
    await page.getByRole('textbox').first().fill('Order 1');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expect.element(text('Order 10')).toBeVisible();

    // The entry of the page in the menu of an area leads to its address without a search.
    await app.navigate('/pages/orders');

    await expect.element(text('Order 01')).toBeVisible();
    await expect.element(page.getByRole('textbox').first()).toHaveValue('');
  });

  it('keeps the marked row when a file of another row is clicked', async () => {
    const stock: FakePage = {
      render: values => ({
        name: 'stock',
        title: 'Stock',
        time_zone: 'UTC',
        blocks: [
          {
            type: 'table',
            key: 'items',
            source: 'stock',
            params: {},
            selectable: true,
            search: false,
            page_size: 20,
            columns: null,
            sort: null,
            selected: values.items ?? null,
          },
        ],
      }),
      records: () => ({
        data_model: 'Stock',
        COUNT: 2,
        ITEMS: ['r1', 'r2'].map(id => ({
          key: id,
          actions: [],
          data: {
            id,
            version: 1,
            title: `Item ${id}`,
            receipt: [{ filename: `receipt-of-${id}.pdf`, hash: `hash-${id}` }],
          },
        })),
        model: {
          name: 'Stock',
          fields: ['title', 'receipt'].map(name => ({
            name,
            label: name,
            type: name === 'receipt' ? 'file' : 'string',
            nullable: true,
            primary_key: false,
            virtual: name === 'receipt',
            sortable: false,
            filterable: false,
          })),
        },
      }),
    };
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: { stock },
    });
    useFakeBackend(bff.handle);
    const app = renderApp(routes, '/pages/stock?items=r1');
    const marked = page.getByCss('[data-is-selected]');
    await expect.element(marked).toHaveTextContent('Item r1');

    // The test is about the row, not about the download the link opens.
    window.addEventListener(
      'click',
      event => {
        event.preventDefault();
      },
      { capture: true, once: true }
    );
    // On the name of the file, past the icon in front of it.
    await page
      .getByRole('link', { name: 'receipt-of-r2.pdf' })
      .click({ position: { x: 60, y: 8 } });

    await expect.element(marked).toHaveTextContent('Item r1');
    expect(app.router.state.location.search).toBe('?items=r1');
  });

  it('shows the title of a table and what a timeline says while it is empty', async () => {
    const original = ordersPage.render;
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: {
        orders: {
          ...ordersPage,
          render: values => {
            const rendered = original(values);
            return {
              ...rendered,
              blocks: [
                ...rendered.blocks.map(block =>
                  block.type === 'table' ? { ...block, title: 'Open orders' } : block
                ),
                { type: 'timeline', title: 'History', items: [], empty: 'Nothing happened yet.' },
              ],
            };
          },
        },
      },
    });
    useFakeBackend(bff.handle);

    renderApp(routes, '/pages/orders');

    await expect.element(text('Order 01')).toBeVisible();
    await expect.element(page.getByRole('heading', { name: 'Open orders' })).toBeVisible();
    await expect.element(text('Nothing happened yet.')).toBeVisible();
  });

  it('names in a timeline for whom a delegate acted', async () => {
    const step = { subtitle: null, person: 'Ben Klein', state: 'completed', at: null, until: null };
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: {
        orders: {
          ...ordersPage,
          render: () => ({
            name: 'orders',
            title: 'Orders',
            time_zone: 'UTC',
            blocks: [
              {
                type: 'timeline',
                title: 'History',
                items: [
                  { ...step, title: 'Check', on_behalf_of: 'Anna Weber' },
                  { ...step, title: 'Release', on_behalf_of: null },
                  { ...step, title: 'Ship' },
                ],
              },
            ],
          }),
        },
      },
    });
    useFakeBackend(bff.handle);

    renderApp(routes, '/pages/orders');

    await expect.element(text('Completed · Ben Klein · on behalf of Anna Weber')).toBeVisible();
    // Who acted for themselves stands alone, as before.
    expect(text('Completed · Ben Klein').elements()).toHaveLength(2);
  });

  it('shows a placeholder for a block it does not know', async () => {
    const original = ordersPage.render;
    bff = createFakeBff({
      currentUser: user,
      users: [user],
      instances: [],
      tasks: [],
      pages: {
        orders: {
          ...ordersPage,
          render: values => {
            const rendered = original(values);
            return { ...rendered, blocks: [{ type: 'hologram' }, ...rendered.blocks] };
          },
        },
      },
    });
    useFakeBackend(bff.handle);

    renderApp(routes, '/pages/orders');

    await expect.element(page.getByText('This part of the page cannot be shown.')).toBeVisible();
    // The blocks it knows are there all the same.
    await expect.element(text('Order 01')).toBeVisible();
  });

  it('says so when the page does not exist for the user', async () => {
    renderApp(routes, '/pages/unknown');

    await expect
      .element(page.getByText('This page does not exist, or you may not open it.'))
      .toBeVisible();
  });
});
