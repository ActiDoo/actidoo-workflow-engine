// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

// Admin → Projections: what an administrator sees of the projections, and what the
// buttons ask the backend to do. The backend itself is covered by its own tests.

import { describe, expect, it } from 'vitest';
import { page, userEvent } from 'vitest/browser';

import AdminProjectionDetails from '@/pages/admin/projections/AdminProjectionDetails';
import AdminProjections from '@/pages/admin/projections/AdminProjections';
import type { ProjectionFailure, ProjectionRun, ProjectionStatus } from '@/models/models';
import { renderApp, route } from '@/test/app/support/renderApp';
import {
  type FakeFetchCall,
  type FakeFetchResult,
  useFakeBackend,
} from '@/test/support/fakeFetchService';

vi.mock('@/ui5-components/services/FetchService', async () =>
  (await import('@/test/support/fakeFetchService')).mockedFetchService()
);

const facts: ProjectionStatus = {
  name: 'expense_facts',
  workflow: 'ExpenseApproval',
  revision: 2,
  status: 'updating',
  rebuild_started_at: '2026-03-01T09:00:00Z',
  rebuild_finished_at: '2026-03-01T09:05:00Z',
  rebuilt: 40,
  instances: 40,
  pending: 3,
  oldest_pending_since: '2026-03-02T08:00:00Z',
  failed: 1,
  last_success_at: '2026-03-02T08:30:00Z',
};
const steps: ProjectionStatus = {
  ...facts,
  name: 'expense_steps',
  status: 'rebuilding',
  rebuild_finished_at: null,
  rebuilt: 12,
  pending: 0,
  oldest_pending_since: null,
  failed: 0,
};
const failure: ProjectionFailure = {
  workflow_instance_id: 'instance-17',
  attempts: 3,
  last_attempt_at: '2026-03-02T08:20:00Z',
  error: 'KeyError: amount',
  pending_since: '2026-03-02T08:00:00Z',
  requested_revision: 5,
  processed_revision: 4,
  processed_at: '2026-03-01T10:00:00Z',
};
const run: ProjectionRun = {
  id: 91,
  workflow_instance_id: 'instance-17',
  outcome: 'failed',
  workflow_revision: 5,
  projection_revision: 2,
  finished_at: '2026-03-02T08:20:00Z',
  duration_ms: 12,
  row_count: null,
  detail: 'Traceback (most recent call last): KeyError: amount',
};

// What the Data Admin BFF answers, and what it was asked. `refused` are the requests it
// answers with an error.
const fakeAdmin = (refused: string[] = []) => {
  const calls: FakeFetchCall[] = [];
  const handle = (call: FakeFetchCall): FakeFetchResult => {
    const path = call.url.replace(/^.*\/bff\//, '');
    calls.push({ ...call, url: path });
    if (refused.includes(`${call.method} ${path}`)) {
      return { data: { detail: 'Unprocessable' }, response: 422 };
    }
    switch (`${call.method} ${path}`) {
      case 'POST user/my_wfe_user':
        return { data: { id: 'admin', workflows_the_user_is_admin_for: [] } };
      case 'GET admin/projections':
        return { data: { projections: [facts, steps] } };
      case 'POST admin/projection_failures':
        return { data: { ITEMS: [failure], COUNT: 1 } };
      case 'POST admin/projection_runs':
        return { data: { ITEMS: [run], COUNT: 1 } };
      case 'POST admin/retry_projection':
        return { data: { retried: 1 } };
      case 'POST admin/rebuild_projection':
        return { data: { started: true } };
      default:
        throw new Error(`no answer for ${call.method} ${path}`);
    }
  };
  return { handle, to: (path: string) => calls.filter(call => call.url === path) };
};

const routes = [
  route('/admin/projections', <AdminProjections />),
  route('/admin/projections/:projectionName', <AdminProjectionDetails />),
];
const text = (content: string) => page.getByText(content, { exact: true });

describe('Admin → Projections', () => {
  // Wide enough for the header to show its buttons instead of folding them into a menu.
  beforeEach(async () => {
    await page.viewport(1280, 900);
  });

  it('lists the projections with how far each one is', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections');

    await expect.element(text('expense_facts')).toBeVisible();
    await expect.element(text('Updating')).toBeVisible();
    await expect.element(text('Rebuilding (12 of 40)')).toBeVisible();

    // The state on the page is as old as the last request.
    await page.getByRole('button', { name: 'Refresh' }).click();
    await expect.poll(() => admin.to('admin/projections')).toHaveLength(2);
  });

  it('shows what failed for a projection and tries it again on request', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/expense_facts');

    await expect.element(text('KeyError: amount')).toBeVisible();
    expect(admin.to('admin/projection_failures')[0].queryParams?.projection).toBe('expense_facts');
    // The instance leads to its page in the administration.
    await expect
      .element(page.getByRole('link', { name: 'instance-17' }).first())
      .toHaveAttribute('href', '/admin/all-workflows/instance-17');

    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await expect.poll(() => admin.to('admin/retry_projection')).toHaveLength(1);
    expect(admin.to('admin/retry_projection')[0].body).toEqual({
      projection: 'expense_facts',
      workflow_instance_id: 'instance-17',
    });
    // Afterwards the page asks anew what is waiting and what failed.
    await expect.poll(() => admin.to('admin/projections')).toHaveLength(2);
    await expect.poll(() => admin.to('admin/projection_failures')).toHaveLength(2);

    await page.getByRole('button', { name: 'Retry all failed' }).click();
    await expect.poll(() => admin.to('admin/retry_projection')).toHaveLength(2);
    expect(admin.to('admin/retry_projection')[1].body).toEqual({ projection: 'expense_facts' });
  });

  it('says so when what failed cannot be loaded', async () => {
    const admin = fakeAdmin(['POST admin/projection_failures']);
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/expense_facts');

    await expect
      .element(page.getByText('An error has occurred while loading the table data.'))
      .toBeVisible();
    // No answer is not the same as nothing failed.
    expect(text('No update has failed.').query()).toBeNull();
    // The history arrived, and shows.
    await expect.element(text('Show')).toBeVisible();
  });

  it('offers to sort only by what the backend sorts by', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/expense_facts');
    await expect.element(text('KeyError: amount')).toBeVisible();

    // The error can be filtered, not sorted.
    await page.getByRole('columnheader', { name: 'Error' }).click();
    await expect.element(text('Filter').first()).toBeVisible();
    expect(text('Sort Ascending').query()).toBeNull();
    await userEvent.keyboard('{Escape}');

    await page.getByRole('columnheader', { name: 'Attempts' }).click();
    await text('Sort Ascending').click();
    await expect
      .poll(() => admin.to('admin/projection_failures').at(-1)?.queryParams?.sort)
      .toBe('attempts.asc');
  });

  it('asks before it has a projection built anew', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/expense_facts');
    await expect.element(text('KeyError: amount')).toBeVisible();

    await page.getByRole('button', { name: 'Rebuild' }).click();
    const dialog = page.getByRole('dialog', { name: 'Rebuild' });
    await expect.element(dialog).toBeVisible();
    expect(admin.to('admin/rebuild_projection')).toHaveLength(0);

    // The button of the dialog comes after the one in the header that opened it.
    await page.getByRole('button', { name: 'Rebuild' }).last().click();
    await expect.poll(() => admin.to('admin/rebuild_projection')).toHaveLength(1);
    expect(admin.to('admin/rebuild_projection')[0].body).toEqual({ projection: 'expense_facts' });
  });

  it('opens the detail of a run from the history', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/expense_facts');

    await page.getByText('Show', { exact: true }).click();

    await expect.element(text('Traceback (most recent call last): KeyError: amount')).toBeVisible();
  });

  it('says so for a projection that is not registered', async () => {
    const admin = fakeAdmin();
    useFakeBackend(admin.handle);
    renderApp(routes, '/admin/projections/unknown');

    await expect.element(text('Projection not found.')).toBeVisible();
    expect(admin.to('admin/projection_failures')).toHaveLength(0);
  });
});
