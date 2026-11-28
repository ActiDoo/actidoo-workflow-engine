// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import { type useTranslation } from '@/i18n';
import { type ProjectionStatus } from '@/models/models';

/** How far a projection is, in words; a rebuild with its progress. */
export const statusText = (
  projection: ProjectionStatus,
  t: ReturnType<typeof useTranslation>['t']
): string =>
  projection.status === 'rebuilding'
    ? t('projections.status.rebuilding', {
        done: projection.rebuilt,
        of: projection.instances,
      })
    : t(`projections.status.${projection.status}`);
