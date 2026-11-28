// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// In-memory stand-in for the BFF endpoints an app test touches. It keeps a small world of
// users, workflow instances and tasks, applies admin changes to it and answers the reads
// from the current state, so a test can check whether the UI reflects a change made
// elsewhere. Anything it does not know is an error - a test should never hit an
// endpoint the fake does not model.

import type { DataRowsResponse, DataVersionChainResponse } from '@/models/dataViewer';
import type { TaskItem, User, WorkflowInstance } from '@/models/models';
import type { AggregateResponse, Area, PageResponse, TaskFormResponse } from '@/models/pages';
import type { FakeFetchCall, FakeFetchResult } from '@/test/support/fakeFetchService';

export type FakeBffCall = FakeFetchCall;

interface FakeTask {
  id: string;
  title: string;
  instanceId: string;
  assignedUserId: string | null;
  /** What was submitted, once the task is completed. */
  submitted?: Record<string, unknown>;
}

interface FakeInstance {
  id: string;
  name: string;
  title: string;
}

/** Stands in for a registered page and the data sources it uses. */
export interface FakePage {
  /** What the page function answers for these inputs and selections. */
  render: (values: Record<string, string>) => PageResponse;
  /** The records of a source for its parameters and what the table asks for. */
  records: (
    source: string,
    params: Record<string, unknown>,
    query: Record<string, string>
  ) => DataRowsResponse;
  versions?: (source: string, id: string) => DataVersionChainResponse | undefined;
  /** What a key figure or a chart of the page shows, for the parameters of its source. */
  aggregate?: (
    source: string,
    params: Record<string, unknown>,
    query: Record<string, string>
  ) => AggregateResponse;
  /** The completed form of a task, if the page lets the user read it. */
  form?: (instance: string, task: string) => TaskFormResponse | undefined;
  /** The id of the workflow instance that the action of a record starts, if the record offers it. */
  act?: (key: string, action: string) => string | undefined;
}

export interface FakeBffOptions {
  currentUser: User;
  users: User[];
  instances: FakeInstance[];
  tasks: FakeTask[];
  pages?: Record<string, FakePage>;
  /** What the menu offers the current user. */
  areas?: Area[];
}

// getApiUrl() prefixes the BFF base (e.g. http://localhost/api/wfe/bff/); routes are matched
// on the part after it, without query string.
const path = (url: string): string => url.replace(/^.*\/bff\//, '').replace(/\?.*$/, '');

// The form every fake task has: one line of text.
const NOTE_FORM = {
  jsonschema: { type: 'object', properties: { note: { type: 'string', title: 'Note' } } },
  uischema: {
    'ui:field': 'layout',
    'ui:layout': { Row_1: ['note'] },
    'ui:templateMode': 'off',
    note: { 'ui:description': '', 'ui:path': ['note'] },
  },
};

const PAGE_ROUTE = /^GET user\/pages\/([^/]+)(?:\/sources\/([^/]+)\/(records|aggregate))?$/;
const ACTION_ROUTE =
  /^POST user\/pages\/([^/]+)\/sources\/[^/]+\/records\/([^/]+)\/actions\/([^/]+)$/;
const VERSIONS_ROUTE = /^GET user\/pages\/([^/]+)\/sources\/([^/]+)\/records\/([^/]+)\/versions$/;
const FORM_ROUTE =
  /^GET user\/pages\/([^/]+)\/sources\/[^/]+\/instances\/([^/]+)\/tasks\/([^/]+)\/form$/;

export const createFakeBff = (options: FakeBffOptions) => {
  const { currentUser, users, instances, tasks, pages = {}, areas = [] } = options;
  const calls: FakeBffCall[] = [];

  const userById = (id: string | null): User | undefined => users.find(user => user.id === id);
  const instanceById = (id: string): FakeInstance | undefined =>
    instances.find(instance => instance.id === id);

  const taskItem = (task: FakeTask): TaskItem => {
    const instance = instanceById(task.instanceId);
    return {
      id: task.id,
      name: task.id,
      title: task.title,
      lane: 'Approver',
      lane_roles: [],
      state_ready: true,
      created_at: new Date('2026-01-01T09:00:00Z'),
      assigned_user: userById(task.assignedUserId),
      workflow_instance: instance
        ? { id: instance.id, name: instance.name, title: instance.title }
        : undefined,
    };
  };

  // Like the backend, the open list shows an instance if one of its ready tasks is
  // available to the current user - here: assigned to them.
  const openInstancesForCurrentUser = (): WorkflowInstance[] =>
    instances
      .map(instance => ({
        id: instance.id,
        name: instance.name,
        title: instance.title,
        is_completed: false,
        active_tasks: tasks
          .filter(
            task =>
              task.instanceId === instance.id &&
              task.assignedUserId === currentUser.id &&
              !task.submitted
          )
          .map(task => ({
            id: task.id,
            name: task.id,
            title: task.title,
            assigned_user: userById(task.assignedUserId),
          })),
      }))
      .filter(instance => instance.active_tasks.length > 0);

  const instanceMeta = (instance: FakeInstance) => ({
    id: instance.id,
    title: instance.title,
    subtitle: null,
    is_completed: tasks.every(task => task.instanceId !== instance.id || !!task.submitted),
  });

  // The ready tasks of an instance that are the current user's, with their form.
  const readyTasks = (instanceId: string | undefined) => {
    const instance = instances.find(candidate => candidate.id === instanceId);
    return {
      usertasks: tasks
        .filter(
          task =>
            task.instanceId === instanceId &&
            task.assignedUserId === currentUser.id &&
            !task.submitted
        )
        .map(task => ({
          id: task.id,
          name: task.id,
          title: task.title,
          lane: 'Approver',
          ...NOTE_FORM,
          data: {},
          assigned_user: userById(task.assignedUserId),
          assigned_to_me: true,
        })),
      workflow_instance: instance ? instanceMeta(instance) : null,
    };
  };

  // What a list of instances is narrowed to: the named workflows and the text searched for.
  const asked =
    (queryParams: FakeFetchCall['queryParams']) =>
    (instance: WorkflowInstance): boolean => {
      const { workflow_name: names, search } = (queryParams ?? {}) as {
        workflow_name?: string | string[];
        search?: string;
      };
      return (
        (names === undefined || ([] as string[]).concat(names).includes(instance.name ?? '')) &&
        (!search || (instance.title ?? '').toLowerCase().includes(search.toLowerCase()))
      );
    };

  const handle = ({ method, url, body, queryParams }: FakeFetchCall): FakeFetchResult => {
    calls.push({ method, url: path(url), body, queryParams });
    const route = `${method} ${path(url)}`;

    const actionRoute = ACTION_ROUTE.exec(route);
    if (actionRoute) {
      const [, pageName, key, action] = actionRoute;
      const started = pages[decodeURIComponent(pageName)]?.act?.(
        decodeURIComponent(key),
        decodeURIComponent(action)
      );
      return started
        ? { data: { workflow_instance_id: started } }
        : { data: { detail: 'Not found' }, response: 404 };
    }

    const versionsRoute = VERSIONS_ROUTE.exec(route);
    if (versionsRoute) {
      const [, pageName, source, id] = versionsRoute.map(decodeURIComponent);
      const versions = pages[pageName]?.versions?.(source, id);
      return versions ? { data: versions } : { data: {}, response: 404 };
    }

    const formRoute = FORM_ROUTE.exec(route);
    if (formRoute) {
      const [, pageName, instance, task] = formRoute;
      const form = pages[decodeURIComponent(pageName)]?.form?.(instance, task);
      return form ? { data: form } : { data: { detail: 'Not found' }, response: 404 };
    }

    const pageRoute = PAGE_ROUTE.exec(route);
    if (pageRoute) {
      const [, pageName, sourceName, asked] = pageRoute;
      const fakePage = pages[decodeURIComponent(pageName)];
      // Like the backend: a page that does not exist and one the user may not open look alike.
      if (!fakePage) return { data: { detail: 'Not found' }, response: 404 };
      if (sourceName === undefined) return { data: fakePage.render(queryParams ?? {}) };
      const { params = '{}', ...query } = queryParams ?? {};
      const answer = asked === 'aggregate' ? fakePage.aggregate : fakePage.records;
      if (!answer) return { data: { detail: 'Not found' }, response: 404 };
      return { data: answer(decodeURIComponent(sourceName), JSON.parse(params), query) };
    }

    switch (route) {
      case 'POST user/my_wfe_user':
        return { data: currentUser, response: 200 };

      case 'GET user/areas':
        return { data: areas, response: 200 };

      case 'POST user/start_workflow': {
        // The instance exists at once, with a first task for who started it.
        const started = instances.filter(instance => instance.id.startsWith('inst-started'));
        const id = started.length === 0 ? 'inst-started' : `inst-started-${started.length + 1}`;
        const name = String((body as { name?: string } | undefined)?.name);
        instances.push({
          id,
          name,
          title: `${name} ${started.length + 1}`,
        });
        tasks.push({
          id: `task-${id}`,
          title: 'Enter',
          instanceId: id,
          assignedUserId: currentUser.id,
        });
        return { data: { workflow_instance_id: id }, response: 200 };
      }

      // What the start dialog in the header of the application loads.
      case 'GET user/workflows':
        return { data: { workflows: [] } };
      case 'GET user/pinned_workflows':
        return { data: { pinned_workflow_names: [] } };

      case 'POST user/workflow_instances_with_tasks/ready':
        return {
          data: {
            ITEMS: openInstancesForCurrentUser().filter(asked(queryParams)),
            NEXT_CURSOR: null,
          },
          response: 200,
        };

      case 'GET user/my_usertasks/ready':
        // The store writes the query of a GET into its address.
        return {
          data: readyTasks(
            new URL(url, 'http://fake').searchParams.get('workflow_instance_id') ?? undefined
          ),
        };

      case 'POST user/submit_task_data': {
        const task = tasks.find(candidate => candidate.id === queryParams?.task_id);
        if (!task) return { data: undefined, response: 404 };
        task.submitted = body as Record<string, unknown>;
        return { data: readyTasks(task.instanceId) };
      }

      case 'POST admin/all_tasks': {
        const wanted = queryParams?.f_id;
        const items = tasks.filter(task => !wanted || task.id === wanted).map(taskItem);
        return { data: { ITEMS: items, COUNT: items.length }, response: 200 };
      }

      case 'POST admin/search_wf_users': {
        const search = String(
          (body as { search?: string } | undefined)?.search ?? ''
        ).toLowerCase();
        const options = users
          .filter(user => `${user.full_name} ${user.email}`.toLowerCase().includes(search))
          .map(user => ({ value: user.id, label: `${user.full_name} (${user.email})` }));
        return { data: { options }, response: 200 };
      }

      case 'POST admin/assign_task': {
        const request = body as { task_id?: string; user_id?: string };
        const task = tasks.find(candidate => candidate.id === request.task_id);
        const userId = request.user_id;
        if (!task || !userId || !userById(userId)) return { data: undefined, response: 404 };
        task.assignedUserId = userId;
        return { data: taskItem(task), response: 200 };
      }

      default:
        throw new Error(`fake BFF: no handler for ${route}`);
    }
  };

  const callsTo = (urlPath: string): FakeBffCall[] => calls.filter(call => call.url === urlPath);

  return { handle, calls, callsTo };
};

export type FakeBff = ReturnType<typeof createFakeBff>;
