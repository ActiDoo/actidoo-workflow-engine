// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { useTranslation } from '@/i18n';
import { WorkflowState } from '@/models/models';
import { WeDataKey } from '@/store/generic-data/setup';
import { WeSideBarList } from '@/utils/components/WeSideBarList';

interface Props {
  areaId: string;
  // The workflows of the area. The list shows instances of these only.
  workflows: string[];
  // The instance that is open, if any.
  selectedId?: string;
}

/**
 * What waits for the user in an area, below its navigation: the workflow instances of
 * the area with an open task for them. A started instance shows here at once.
 */
export const AreaTasks: React.FC<Props> = ({ areaId, workflows, selectedId }) => {
  const { t } = useTranslation();
  return (
    <div className="flex min-h-0 flex-1 flex-col border-0 border-t border-solid border-neutral-200">
      <div className="shrink-0 px-4 pt-3 pb-1 text-sm font-semibold">{t('areas.tasks')}</div>
      {/* The list fills what the column has left and scrolls within it. */}
      <div className="relative min-h-0 flex-1">
        <WeSideBarList
          dataKey={WeDataKey.WORKFLOW_INSTANCES_WITH_TASKS}
          state={WorkflowState.READY}
          workflowNames={workflows}
          selectedId={selectedId}
          to={instanceId => `/areas/${encodeURIComponent(areaId)}/instances/${instanceId}`}
          emptyMessage={t('areas.tasksEmpty')}
          className="w-full"
          compact={true}
        />
      </div>
    </div>
  );
};
