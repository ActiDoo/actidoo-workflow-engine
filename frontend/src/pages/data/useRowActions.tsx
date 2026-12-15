// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { Menu, MenuItem } from '@ui5/webcomponents-react';
import { DataActionSchema } from '@/models/dataViewer';
import { type DataColumnOptions } from '@/pages/data/buildDataColumns';
import { ConfirmRecordActionDialog } from '@/pages/data/ConfirmRecordActionDialog';

type Row = Record<string, unknown>;

interface PendingAction {
  row: Row;
  action: DataActionSchema;
}

interface OpenActionMenu {
  actions: DataActionSchema[];
  row: Row;
  openerId: string;
}

// Rough px width a Transparent button needs for a label, plus the gap between
// two of them. Only used to decide inline vs. menu — no measuring needed.
const buttonWidth = (label: string): number => label.length * 7.5 + 40;
const ACTIONS_MAX_WIDTH = 340;

export interface RowActions {
  /** The actions column for buildDataColumns; nothing while the table has no actions. */
  column: DataColumnOptions['actions'];
  /** The menu of a row and the confirmation before a start. Render them once next to the table. */
  dialogs: React.ReactNode;
}

/**
 * The follow-up workflows that the rows of a table offer: the column that shows them,
 * the menu for rows with many, and the confirmation before a start. Every row carries
 * its actions in `__actions`; `start` is called when the user confirms.
 */
export const useRowActions = (
  rows: Row[],
  hasActions: boolean,
  start: (row: Row, action: DataActionSchema) => void,
  starting: boolean
): RowActions => {
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);
  const [actionMenu, setActionMenu] = useState<OpenActionMenu | null>(null);

  // Size the actions column by its content instead of a fixed width. Rows have a
  // fixed height, so buttons that don't fit side by side would wrap and overlap
  // the neighbouring rows — those rows get a dropdown menu instead.
  const widestActions = rows.reduce(
    (max, r) =>
      Math.max(
        max,
        ((r.__actions ?? []) as DataActionSchema[]).reduce(
          (sum, a) => sum + buttonWidth(a.label),
          0
        )
      ),
    0
  );
  const actionsAsMenu = widestActions > ACTIONS_MAX_WIDTH;
  const actionsWidth = actionsAsMenu
    ? 110 // icon-only overflow trigger, the header text sets the minimum
    : Math.min(ACTIONS_MAX_WIDTH, Math.max(140, Math.ceil(widestActions) + 16));

  const column: DataColumnOptions['actions'] = hasActions
    ? {
        onAction: (row, action) => {
          setPendingAction({ row, action });
        },
        asMenu: actionsAsMenu,
        onOpenMenu: (row, openerId) => {
          setActionMenu({ actions: (row.__actions ?? []) as DataActionSchema[], row, openerId });
        },
        width: actionsWidth,
      }
    : undefined;

  const dialogs = (
    <>
      {actionMenu &&
        createPortal(
          <Menu
            open
            opener={actionMenu.openerId}
            onAfterClose={() => {
              setActionMenu(null);
            }}
            onItemClick={e => {
              const index = Number((e.detail.item as HTMLElement).dataset.index);
              const action = actionMenu.actions[index];
              if (action) setPendingAction({ row: actionMenu.row, action });
              setActionMenu(null);
            }}>
            {actionMenu.actions.map((action, index) => (
              <MenuItem key={action.key} data-index={index} text={action.label} />
            ))}
          </Menu>,
          document.body
        )}
      <ConfirmRecordActionDialog
        action={pendingAction?.action ?? null}
        busy={starting}
        onConfirm={() => {
          if (pendingAction) start(pendingAction.row, pendingAction.action);
        }}
        onClose={() => {
          setPendingAction(null);
        }}
      />
    </>
  );

  return {
    column,
    dialogs,
  };
};
