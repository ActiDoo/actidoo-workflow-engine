// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { type UseQueryResult } from 'react-query';
import { type AggregateRequest, type AggregateResponse } from '@/models/pages';
import { type PagesRequestError, usePagesQuery } from '@/pages/extension-pages/usePagesQuery';

/** The count, sum or average a key figure or a chart shows, fetched from its data source. */
export const useAggregate = (
  pageName: string,
  asked: AggregateRequest & { group_by?: string; bucket?: string | null }
): UseQueryResult<AggregateResponse, PagesRequestError> =>
  usePagesQuery<AggregateResponse>(
    [pageName, 'aggregate', asked.source],
    `user/pages/${encodeURIComponent(pageName)}/sources/${encodeURIComponent(
      asked.source
    )}/aggregate`,
    {
      params: JSON.stringify(asked.params),
      measure: asked.measure,
      ...(asked.field ? { field: asked.field } : {}),
      ...(asked.group_by ? { group_by: asked.group_by } : {}),
      ...(asked.bucket ? { bucket: asked.bucket } : {}),
    }
  );
