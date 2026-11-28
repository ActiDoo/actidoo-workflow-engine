// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { useQuery, type UseQueryResult } from 'react-query';
import { environment } from '@/environment';
import { useTranslation } from '@/i18n';
import { fetchGet } from '@/ui5-components/services/FetchService';

export class PagesRequestError extends Error {
  constructor(public readonly status: number) {
    super(`Pages request failed with ${status}`);
  }
}

const get = async <T>(path: string, query: Record<string, string>): Promise<T> => {
  let result;
  try {
    result = await fetchGet(`${environment.pagesApiUrl}${path}`, query);
  } catch (error) {
    throw new PagesRequestError(
      (error as { response?: { status?: number } })?.response?.status ?? 0
    );
  }
  if (result.response !== 200) throw new PagesRequestError(result.response);
  return result.data as T;
};

/**
 * Cache each BFF resource by its URL path, query parameters and language.
 */
export const usePagesQuery = <T>(
  path: string,
  query: Record<string, string>
): UseQueryResult<T, PagesRequestError> => {
  const { language } = useTranslation();
  return useQuery<T, PagesRequestError>(
    ['pages', path, query, language],
    async () => await get<T>(path, query),
    { keepPreviousData: true, retry: false, refetchOnWindowFocus: false }
  );
};
