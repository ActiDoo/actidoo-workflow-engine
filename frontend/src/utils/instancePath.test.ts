// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { describe, expect, it } from 'vitest';
import { instancePath, showsOpenTask, tasksHome } from '@/utils/instancePath';

describe('instancePath', () => {
  it('keeps an instance in the area the user is in', () => {
    expect(instancePath('/areas/sales/pages/orders', 'i1')).toBe('/areas/sales/instances/i1');
    expect(instancePath('/areas/sales/instances/i0/t0', 'i1')).toBe('/areas/sales/instances/i1');
  });

  it('opens it in the task view from anywhere else', () => {
    expect(instancePath('/my-workflows/all', 'i1')).toBe('/tasks/open/i1');
    expect(instancePath('/tasks/open', 'i1')).toBe('/tasks/open/i1');
  });
});

describe('tasksHome', () => {
  it('is the place without a task, in the area or in the task view', () => {
    expect(tasksHome('/areas/sales/instances/i1/t1')).toBe('/areas/sales/instances');
    expect(tasksHome('/tasks/open/i1/t1')).toBe('/tasks/open');
    // A page may be named `areas`; opened on its own it is in no area.
    expect(tasksHome('/pages/areas/records/stock/r1')).toBe('/tasks/open');
  });
});

describe('showsOpenTask', () => {
  it('tells an open task from other pages', () => {
    expect(showsOpenTask('/wfe/tasks/open/i1/t1')).toBe(true);
    expect(showsOpenTask('/wfe/areas/sales/instances/i1/t1')).toBe(true);
    expect(showsOpenTask('/wfe/areas/sales/instances/i1')).toBe(false);
    expect(showsOpenTask('/wfe/areas/sales/pages/orders')).toBe(false);
    expect(showsOpenTask('/wfe/tasks/completed/i1/t1')).toBe(false);
  });
});
