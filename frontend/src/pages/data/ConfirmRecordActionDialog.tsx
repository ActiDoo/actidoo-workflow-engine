// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { createPortal } from 'react-dom';
import { BusyIndicator, Button, ButtonDesign, Dialog, Text } from '@ui5/webcomponents-react';
import { useTranslation } from '@/i18n';
import { DataActionSchema } from '@/models/dataViewer';

interface Props {
  /** The follow-up workflow to confirm; the dialog is open while there is one. */
  action: DataActionSchema | null;
  /** A start is under way; the buttons wait for its answer. */
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

/** The confirmation before a follow-up workflow of a record starts. */
export const ConfirmRecordActionDialog: React.FC<Props> = ({
  action,
  busy,
  onConfirm,
  onClose,
}) => {
  const { t } = useTranslation();
  return createPortal(
    <Dialog
      open={!!action}
      headerText={t('data.confirmStartHeader')}
      // UI5 closes itself on ESC; sync the React state or reopening is a no-op.
      onAfterClose={onClose}>
      <div className="flex flex-col gap-4 p-2">
        <Text>{t('data.confirmStartText', { label: action?.label ?? '' })}</Text>
        <div className="flex justify-end gap-2">
          <Button design={ButtonDesign.Transparent} disabled={busy} onClick={onClose}>
            {t('data.cancel')}
          </Button>
          <BusyIndicator active={busy} delay={0}>
            <Button
              design={ButtonDesign.Emphasized}
              disabled={busy}
              onClick={() => {
                if (!busy) onConfirm();
              }}>
              {t('data.start')}
            </Button>
          </BusyIndicator>
        </div>
      </div>
    </Dialog>,
    document.body
  );
};
