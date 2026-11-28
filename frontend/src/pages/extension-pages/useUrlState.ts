// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { useCallback, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';

export interface UrlState {
  params: URLSearchParams;
  /**
   * Changes the address of the page. The one owner of the search parameters: what
   * several blocks change in the same tick ends up in one navigation, none overwriting
   * the other. The navigation replaces the history entry, so the back button leaves
   * the page instead of undoing a filter.
   */
  update: (change: (params: URLSearchParams) => void) => void;
}

export const useUrlState = (): UrlState => {
  const [params, setSearchParams] = useSearchParams();
  const latest = useRef(params);
  latest.current = params;
  const pending = useRef<URLSearchParams | null>(null);

  const update = useCallback(
    (change: (params: URLSearchParams) => void): void => {
      if (pending.current === null) {
        pending.current = new URLSearchParams(latest.current);
        queueMicrotask(() => {
          const next = pending.current;
          pending.current = null;
          if (next) setSearchParams(next, { replace: true });
        });
      }
      change(pending.current);
    },
    [setSearchParams]
  );

  return { params, update };
};
