// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

const AREA = /^\/areas\/([^/]+)/;

/**
 * Where the user works on tasks, seen from where they are: inside the area they are
 * in, otherwise in the task view. Without a task this place says that none is chosen.
 */
export const tasksHome = (pathname: string): string => {
  const area = AREA.exec(pathname);
  return area ? `/areas/${area[1]}/instances` : '/tasks/open';
};

/** Where a workflow instance opens: a workflow started in an area stays in that area. */
export const instancePath = (pathname: string, instanceId: string): string =>
  `${tasksHome(pathname)}/${instanceId}`;

/** Whether the address shows a task that is open for the user to work on. */
export const showsOpenTask = (pathname: string): boolean =>
  pathname.includes('/tasks/open/') || /\/areas\/[^/]+\/instances\/[^/]+\/[^/]+$/.test(pathname);
