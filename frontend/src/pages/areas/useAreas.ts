// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { type UseQueryResult } from 'react-query';
import { type Area } from '@/models/pages';
import { type PagesRequestError, usePagesQuery } from '@/pages/extension-pages/usePagesQuery';

/** The areas of the menu with the entries the current user may use. */
export const useAreas = (): UseQueryResult<Area[], PagesRequestError> =>
  usePagesQuery<Area[]>(['areas'], 'user/areas', {});

/** Where an entry leads inside its area; a workflow start leads nowhere, it starts. */
export const entryPath = (areaId: string, kind: string, target: string): string | undefined => {
  if (kind === 'page') return `/areas/${areaId}/pages/${encodeURIComponent(target)}`;
  return undefined;
};
