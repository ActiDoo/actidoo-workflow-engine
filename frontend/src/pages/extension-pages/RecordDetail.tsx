// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { startRecordWorkflow } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';
import { useSelectUiLoading } from '@/store/ui/selectors';
import { useDispatch } from 'react-redux';
import { useLocation, useParams, useSearchParams } from 'react-router-dom';
import {
  BusyIndicator,
  Button,
  ButtonDesign,
  Dialog,
  Link,
  List,
  MessageStrip,
  MessageStripDesign,
  StandardListItem,
  Text,
} from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/history';
import { PcDynamicPage } from '@/ui5-components';
import { usePagesQuery } from '@/pages/extension-pages/usePagesQuery';
import { type DataVersionChainResponse, type DataActionSchema } from '@/models/dataViewer';
import type { CurrentRecordBlock } from '@/models/pages';
import { FormatFieldCtx, formatFieldValue } from '@/pages/data/formatFieldValue';
import { pageSourcePath, recordApiPath, recordFileUrl } from '@/services/ApiService';
import { useTranslation } from '@/i18n';

const shortId = (id: string): string => id.slice(0, 8);

const RecordDetail: React.FC = () => {
  const { pageName = '', sourceName = '', recordId = '' } = useParams();
  const recordPath = recordApiPath(pageName, sourceName, recordId);
  return (
    <RecordVersions
      key={recordPath}
      sourcePath={pageSourcePath(pageName, sourceName)}
      recordPath={recordPath}
      recordId={recordId}
    />
  );
};

export const CurrentRecordView: React.FC<{ pageName: string; block: CurrentRecordBlock }> = ({
  pageName,
  block,
}) => (
  <RecordVersions
    key={JSON.stringify([pageName, block.source, block.record, block.params])}
    sourcePath={pageSourcePath(pageName, block.source)}
    recordPath={recordApiPath(pageName, block.source, block.record)}
    recordId={block.record}
    current={block}
  />
);

const RecordVersions: React.FC<{
  sourcePath: string;
  recordPath: string;
  recordId: string;
  current?: CurrentRecordBlock;
}> = ({ sourcePath, recordPath, recordId, current }) => {
  const { t, language } = useTranslation();
  const dispatch = useDispatch();
  const { pathname } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedVersion = current ? null : searchParams.get('version');
  const [historyOpen, setHistoryOpen] = useState(selectedVersion !== null);
  const [pendingAction, setPendingAction] = useState<DataActionSchema | null>(null);
  const actionLoading = useSelectUiLoading(WeDataKey.START_WORKFLOW, 'POST');
  // The parameters of the source, as the table that led here passed them.
  const sourceParams = current
    ? JSON.stringify(current.params)
    : searchParams.get('params') ?? '{}';
  const result = usePagesQuery<DataVersionChainResponse>(recordPath + '/versions', {
    params: sourceParams,
  });
  const chain = result.data;
  const versions = chain?.versions ?? [];
  const availableFields = chain?.model?.fields ?? [];
  const fields = current?.fields
    ? current.fields.flatMap(name => availableFields.filter(field => field.name === name))
    : availableFields;
  const modelLabel = chain?.model?.label ?? chain?.model.name ?? '';
  const actions = chain?.actions ?? [];
  const headIndex = versions.length - 1; // endpoint returns oldest-first → head is last
  const selectedIndex = versions.findIndex(
    version => String(version.data.version) === selectedVersion
  );
  const idx = selectedIndex >= 0 ? selectedIndex : headIndex;
  const selected = versions[idx];
  const isHead = idx === headIndex;

  // Record identity in the header — from the head version, so the page title does
  // not jump while browsing the history. Falls back to the short id when the
  // record carries no title.
  const head = versions[headIndex];
  const recordTitle = head ? String(head.data?.title ?? shortId(recordId)) : null;
  const pageTitle = recordTitle ? `${modelLabel}: ${recordTitle}` : modelLabel;

  // Version selection with URL mirroring (?version=N, replace so the browser back
  // button never steps through version states).
  const selectVersion = (i: number): void => {
    setSearchParams(
      current => {
        const next = new URLSearchParams(current);
        if (i === headIndex) next.delete('version');
        else next.set('version', String(versions[i].data.version));
        return next;
      },
      { replace: true }
    );
  };

  const formatDate = (iso: string | null): string =>
    iso ? new Date(iso).toLocaleString(language) : '';

  const ctxFor = (versionData: Record<string, unknown>): FormatFieldCtx => ({
    language,
    t,
    // Attachments are addressed per record version.
    fileUrl: ref => recordFileUrl(recordPath, versionData?.version, ref.hash, sourceParams),
  });

  const confirmAction = (): void => {
    if (pendingAction && !actionLoading) {
      dispatch(startRecordWorkflow(sourcePath, recordId, pendingAction.key, sourceParams));
    }
  };

  // Actions act on the current record, so they are only offered while viewing the head.
  const headActions = isHead ? actions : [];

  const toggleHistory = (): void => {
    if (historyOpen) selectVersion(headIndex);
    setHistoryOpen(!historyOpen);
  };

  const toolbar = (
    <div className="flex gap-2">
      {headActions.map(action => (
        <Button
          key={action.key}
          design={ButtonDesign.Transparent}
          onClick={() => {
            setPendingAction(action);
          }}>
          {action.label}
        </Button>
      ))}
      {!current && versions.length > 1 && (
        <Button icon="history" design={ButtonDesign.Transparent} onClick={toggleHistory}>
          {t('data.history')}
        </Button>
      )}
    </div>
  );
  const content = (
    <>
      {result.isLoading ? (
        <BusyIndicator active className="self-center mt-8" />
      ) : result.isError ? (
        <MessageStrip design={MessageStripDesign.Negative} hideCloseButton className="block">
          {t('table.loadingError')}
        </MessageStrip>
      ) : !selected ? (
        <Text>{t('data.notFound')}</Text>
      ) : (
        <div className="flex flex-col lg:flex-row gap-4 lg:items-start">
          <div className="flex-1 min-w-0">
            {!isHead && (
              <MessageStrip
                design={MessageStripDesign.Information}
                hideCloseButton
                className="mb-4 block">
                {t('data.viewingOldVersion', { date: formatDate(selected.created_at) })}{' '}
                {t('data.actionsOnlyOnCurrent')}{' '}
                <Link
                  onClick={() => {
                    selectVersion(headIndex);
                  }}>
                  {t('data.backToCurrent')}
                </Link>
              </MessageStrip>
            )}
            <div className="bg-white rounded-lg shadow-sm p-6 space-y-3">
              {fields.map(field => (
                <div key={field.name} className="flex gap-4">
                  <div className="w-48 shrink-0 text-neutral-700">{field.label}</div>
                  <div className="flex-1 min-w-0 break-words">
                    {formatFieldValue(field, selected.data[field.name], ctxFor(selected.data))}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {historyOpen && (
            <div className="w-full lg:w-80 lg:shrink-0 bg-white rounded-lg shadow-sm flex flex-col lg:sticky lg:top-4 max-h-[70vh]">
              <div className="px-3 py-2 border-b border-border-subtle font-bold">
                {t('data.historyPanelTitle', { count: String(versions.length) })}
              </div>
              <div className="overflow-y-auto">
                <List>
                  {versions
                    .map((_, i) => versions.length - 1 - i) // newest first
                    .map(realIdx => {
                      const v = versions[realIdx];
                      const isHeadEntry = realIdx === headIndex;
                      return (
                        <StandardListItem
                          key={realIdx}
                          className="h-auto"
                          selected={realIdx === idx}
                          onClick={() => {
                            selectVersion(realIdx);
                          }}>
                          <div className="py-1">
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate">{formatDate(v.created_at)}</span>
                              {isHeadEntry && (
                                <span className="text-xs text-brand-primary shrink-0">
                                  {t('data.currentVersion')}
                                </span>
                              )}
                            </div>
                            {v.action && (
                              <div className="text-xs text-neutral-700">
                                {t('data.versionAction.' + v.action, v.action)}
                              </div>
                            )}
                          </div>
                        </StandardListItem>
                      );
                    })}
                </List>
              </div>
            </div>
          )}
        </div>
      )}

      {createPortal(
        <Dialog
          open={!!pendingAction}
          headerText={t('data.confirmStartHeader')}
          // UI5 closes itself on ESC; sync the React state or reopening is a no-op.
          onAfterClose={() => {
            setPendingAction(null);
          }}>
          <div className="flex flex-col gap-4 p-2">
            <Text>{t('data.confirmStartText', { label: pendingAction?.label ?? '' })}</Text>
            <div className="flex justify-end gap-2">
              <Button
                design={ButtonDesign.Transparent}
                disabled={actionLoading}
                onClick={() => {
                  setPendingAction(null);
                }}>
                {t('data.cancel')}
              </Button>
              <BusyIndicator active={!!actionLoading} delay={0}>
                <Button
                  design={ButtonDesign.Emphasized}
                  disabled={!!actionLoading}
                  onClick={() => {
                    confirmAction();
                  }}>
                  {t('data.start')}
                </Button>
              </BusyIndicator>
            </div>
          </div>
        </Dialog>,
        document.body
      )}
    </>
  );
  if (current) {
    return (
      <section>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xl font-semibold">{recordTitle}</h2>
          {toolbar}
        </div>
        {content}
      </section>
    );
  }
  return (
    <PcDynamicPage
      header={{
        title: pageTitle,
        showBack: true,
        forceBackTo: pathname.slice(0, pathname.lastIndexOf('/records/')),
        actionSection: toolbar,
      }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
      {content}
    </PcDynamicPage>
  );
};

export default RecordDetail;
