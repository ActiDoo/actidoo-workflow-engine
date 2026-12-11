// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { useDispatch } from 'react-redux';
import { Navigate, Outlet, useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  Button,
  ButtonDesign,
  Dialog,
  MessageStrip,
  MessageStripDesign,
  SideNavigation,
  SideNavigationItem,
  Text,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/begin';
import '@ui5/webcomponents-icons/dist/table-view';
import { useTranslation } from '@/i18n';
import { type Area, type AreaEntry } from '@/models/pages';
import { AreaTasks } from '@/pages/areas/AreaTasks';
import { entryPath, useAreas } from '@/pages/areas/useAreas';
import { postRequest } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';
import { WeEmptySection } from '@/utils/components/WeEmptySection';

const ICONS: Record<string, string> = {
  page: 'table-view',
  workflow_start: 'begin',
};

const useArea = (): { area: Area | undefined; loaded: boolean; areaId: string } => {
  const { areaId = '' } = useParams<{ areaId: string }>();
  const areas = useAreas();
  return {
    area: areas.data?.find(candidate => candidate.id === areaId),
    loaded: !areas.isLoading,
    areaId,
  };
};

/** One area: its entries as a side navigation, next to what the chosen entry shows. */
const AreaLayout: React.FC = () => {
  const { t } = useTranslation();
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { area, loaded, areaId } = useArea();
  // The workflow the user asked to start, until they confirm or cancel.
  const [asked, setAsked] = useState<AreaEntry | null>(null);
  // Counts the answers: an entry that starts a workflow is drawn anew after each.
  const [answers, setAnswers] = useState(0);

  if (!area) {
    return loaded ? (
      <div className="p-6">
        <MessageStrip design={MessageStripDesign.Negative} hideCloseButton={true}>
          {t('areas.notFound')}
        </MessageStrip>
      </div>
    ) : null;
  }

  const open = (entry: AreaEntry): void => {
    const path = entryPath(areaId, entry.kind, entry.target);
    if (path) navigate(path);
    // A start creates a workflow instance at once, so the user confirms it first.
    else setAsked(entry);
  };
  const answer = (start: boolean): void => {
    // The start dialog in the header reacts to the answer and opens the first task.
    if (start && asked) dispatch(postRequest(WeDataKey.START_WORKFLOW, { name: asked.target }));
    setAsked(null);
    setAnswers(count => count + 1);
  };

  const workflows = area.workflows ?? [];
  const selectedId = /\/instances\/([^/]+)/.exec(pathname)?.[1];
  return (
    // As tall as the window below the header, so the navigation reaches the bottom.
    <div className="flex items-stretch" style={{ minHeight: 'calc(100vh - 44px)' }}>
      {/* The column stays in view while the content scrolls: its list scrolls within it.
          Like the list of the task view it has no shadow. */}
      <div
        className="sticky top-0 flex shrink-0 flex-col self-start bg-white"
        style={{ height: 'calc(100vh - 44px)' }}>
        <SideNavigation
          className={
            workflows.length > 0 ? 'shrink-0 !h-auto !shadow-none' : 'shrink-0 !shadow-none'
          }
          aria-label={area.label ?? area.id}>
          {area.entries.map(entry => {
            const path = entryPath(areaId, entry.kind, entry.target);
            return (
              <SideNavigationItem
                // An entry that starts a workflow is no place to be: it is drawn anew
                // once the user has answered, so the click does not leave it marked.
                key={`${entry.kind}-${entry.target}${path ? '' : `-${pathname}-${answers}`}`}
                text={entry.label}
                icon={ICONS[entry.kind]}
                selected={!!path && (pathname === path || pathname.startsWith(`${path}/`))}
                onClick={() => {
                  open(entry);
                }}
              />
            );
          })}
        </SideNavigation>
        {/* What the user works on in the area, if the area is about workflows at all. */}
        {workflows.length > 0 ? (
          <AreaTasks areaId={areaId} workflows={workflows} selectedId={selectedId} />
        ) : null}
      </div>
      <div className="flex-1 min-w-0">
        <Outlet />
      </div>
      {createPortal(
        <Dialog
          open={!!asked}
          headerText={asked?.label}
          // UI5 closes itself on ESC; sync the React state or reopening is a no-op.
          onAfterClose={() => {
            if (asked) answer(false);
          }}>
          <div className="flex flex-col gap-4 p-2">
            <Text>{t('areas.confirmStart')}</Text>
            <div className="flex justify-end gap-2">
              <Button
                design={ButtonDesign.Transparent}
                onClick={() => {
                  answer(false);
                }}>
                {t('data.cancel')}
              </Button>
              <Button
                design={ButtonDesign.Emphasized}
                onClick={() => {
                  answer(true);
                }}>
                {t('data.start')}
              </Button>
            </div>
          </div>
        </Dialog>,
        document.body
      )}
    </div>
  );
};

/** What an area shows where the user works on tasks while none is chosen. */
export const AreaNoTask: React.FC = () => {
  const { t } = useTranslation();
  return (
    <WeEmptySection
      icon="activity-items"
      title={t('tasks.noTaskSelectedTitle')}
      text={t('tasks.noTaskSelectedText')}
    />
  );
};

/** An area opened without an entry shows its first one, or its tasks if no entry is a place. */
export const AreaIndex: React.FC = () => {
  const { area, areaId } = useArea();
  if (!area) return null;
  const first = area.entries
    .map(entry => entryPath(areaId, entry.kind, entry.target))
    .find(path => path !== undefined);
  return <Navigate to={first ?? 'instances'} replace />;
};

export default AreaLayout;
