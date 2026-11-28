// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import { environment } from '@/environment';
import { generateApiUrlWithParams, StringDict } from '@/ui5-components';

export function getApiUrl(url: string, queryParams?: StringDict): string {
  return generateApiUrlWithParams(environment.apiUrl, url, queryParams);
}

export function getAuthApiUrl(url: string, queryParams?: StringDict): string {
  return generateApiUrlWithParams(environment.authApiUrl, url, queryParams);
}

// The routes of one record, under the page and the source that deliver it.
export const pageSourcePath = (pageName: string, source: string): string =>
  `user/pages/${encodeURIComponent(pageName)}/sources/${encodeURIComponent(source)}`;

export const recordApiPath = (pageName: string, source: string, key: string): string =>
  `${pageSourcePath(pageName, source)}/records/${encodeURIComponent(key)}`;

export const recordFileUrl = (
  recordPath: string,
  version: unknown,
  hash: string | null | undefined,
  params: string
): string =>
  `${environment.apiUrl}${recordPath}/versions/${String(version)}/attachments/${encodeURIComponent(
    String(hash)
  )}?params=${encodeURIComponent(params)}`;
