// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Button,
  Dialog,
  Link,
  Timeline,
  TimelineItem,
  Title,
  TitleLevel,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/accept';
import '@ui5/webcomponents-icons/dist/decline';
import '@ui5/webcomponents-icons/dist/error';
import '@ui5/webcomponents-icons/dist/pending';
import { useTranslation } from '@/i18n';
import { type TimelineBlock, type TimelineEntry } from '@/models/pages';
import { CompletedFormView } from '@/pages/extension-pages/CompletedFormView';
import { formatDuration } from '@/utils/format/formatDuration';

const ICONS: Record<string, string> = {
  ready: 'pending',
  completed: 'accept',
  error: 'error',
  cancelled: 'decline',
};

// When it began and ended, and how long it took - as far as the times are known.
const when = (item: TimelineEntry, language: string): string => {
  const at = item.at ? new Date(item.at) : undefined;
  const until = item.until ? new Date(item.until) : undefined;
  if (at && until) {
    const duration = formatDuration(until.getTime() - at.getTime(), language);
    return `${at.toLocaleString(language)} – ${until.toLocaleString(language)} (${duration})`;
  }
  return (at ?? until)?.toLocaleString(language) ?? '';
};

export const TimelineBlockView: React.FC<{ pageName: string; block: TimelineBlock }> = ({
  pageName,
  block,
}) => {
  const { t, language } = useTranslation();
  // The item whose submitted form is open in the dialog.
  const [opened, setOpened] = useState<TimelineEntry | null>(null);
  return (
    <div>
      {block.title ? (
        <Title level={TitleLevel.H5} className="mb-2">
          {block.title}
        </Title>
      ) : null}
      {block.items.length === 0 && block.empty ? (
        <p className="text-sm text-text-subtle">{block.empty}</p>
      ) : null}
      <Timeline>
        {block.items.map((item, index) => (
          <TimelineItem
            key={index}
            titleText={item.title}
            subtitleText={when(item, language)}
            icon={item.state ? ICONS[item.state] : undefined}>
            <div>
              {[
                item.state ? t(`pages.timeline.state.${item.state}`, item.state) : null,
                item.subtitle,
                item.person,
                item.on_behalf_of
                  ? t('pages.timeline.onBehalfOf', { name: item.on_behalf_of })
                  : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </div>
            {item.form ? (
              <Link
                onClick={() => {
                  setOpened(item);
                }}>
                {t('pages.timeline.showForm')}
              </Link>
            ) : null}
          </TimelineItem>
        ))}
      </Timeline>
      {createPortal(
        <Dialog
          open={!!opened}
          headerText={opened?.title}
          // UI5 closes itself on ESC; sync the React state or reopening is a no-op.
          onAfterClose={() => {
            setOpened(null);
          }}
          footer={
            <div className="w-full flex justify-end mt-2">
              <Button
                onClick={() => {
                  setOpened(null);
                }}>
                {t('common.actions.close')}
              </Button>
            </div>
          }>
          {opened?.form ? (
            <div className="min-w-[40rem] max-w-7xl">
              <CompletedFormView key={opened.form.task} pageName={pageName} form={opened.form} />
            </div>
          ) : null}
        </Dialog>,
        document.body
      )}
    </div>
  );
};
