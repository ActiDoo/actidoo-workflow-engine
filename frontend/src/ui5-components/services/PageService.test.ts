// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import {
  getQueryParamsFromTableData,
  getTableDataFromQueryParams,
} from '@/ui5-components/services/PageService';
import { AdditionalTableData } from '@/ui5-components/hooks/useAdditionalTableFunctions';

describe('table state in query params', () => {
  it('reads a filter on a nested column back under the column accessor', () => {
    const params = getQueryParamsFromTableData({
      filter: { 'created_by.full_name': 'Ada' },
    } as unknown as AdditionalTableData);

    expect(params).toEqual({ f_created_by___full_name: 'Ada' });
    expect(getTableDataFromQueryParams(params)[2]).toEqual({ 'created_by.full_name': 'Ada' });
  });
});
