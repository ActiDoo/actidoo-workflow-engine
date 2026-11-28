// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React, { useState } from 'react';
import { createPortal } from 'react-dom';
import { useDispatch } from 'react-redux';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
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
import { addToast } from '@/store/ui/actions';
import { WeToastContent } from '@/utils/components/WeToast';
import { instancePath } from '@/utils/instancePath';
import { environment } from '@/environment';
import { usePagesQuery } from '@/pages/extension-pages/usePagesQuery';
import { fetchPost } from '@/ui5-components/services/FetchService';
import { type DataVersionChainResponse, type DataActionSchema } from '@/models/dataViewer';
import {
  FormatFieldCtx,
  formatFieldValue,
  recordApiPath,
  recordFileUrl,
} from '@/pages/data/formatFieldValue';
import { useTranslation } from '@/i18n';

const shortId = (id: string): string => id.slice(0, 8);

const RecordDetail: React.FC = () => {
  const { pageName = '', sourceName = '', recordId = '' } = useParams();
  const recordPath = recordApiPath(pageName, sourceName, recordId);
  return <RecordVersions key={recordPath} recordPath={recordPath} recordId={recordId} />;
};

const RecordVersions: React.FC<{ recordPath: string; recordId: string }> = ({
  recordPath,
  recordId,
}) => {
  const { t, language } = useTranslation();
  const dispatch = useDispatch();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedVersion = searchParams.get('version');
  const [historyOpen, setHistoryOpen] = useState(selectedVersion !== null);
  const [pendingAction, setPendingAction] = useState<DataActionSchema | null>(null);
  const [actionLoading, setActionLoading] = useState(false);
  // The parameters of the source, as the table that led here passed them.
  const sourceParams = searchParams.get('params') ?? '{}';
  const result = usePagesQuery<DataVersionChainResponse>(
    [recordPath, sourceParams],
    recordPath + '/versions',
    { params: sourceParams }
  );
  const chain = result.data;
  const versions = chain?.versions ?? [];
  const fields = chain?.model?.fields ?? [];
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

  const confirmAction = async (): Promise<void> => {
    if (!pendingAction || actionLoading) return;
    setActionLoading(true);
    try {
      const result = await fetchPost(
        `${environment.pagesApiUrl}${recordPath}/actions/${encodeURIComponent(pendingAction.key)}`,
        {},
        { params: sourceParams }
      );
      if (result.response !== 200) throw new Error(String(result.response));
      dispatch(addToast(<WeToastContent type="success" text={t('data.startSuccess')} />));
      setPendingAction(null);
      navigate(instancePath(pathname, String(result.data.workflow_instance_id)));
    } catch {
      dispatch(addToast(<WeToastContent type="error" text={t('data.startError')} />));
    } finally {
      setActionLoading(false);
    }
  };

  // Actions act on the current record, so they are only offered while viewing the head.
  const headActions = isHead ? actions : [];

  const toggleHistory = (): void => {
    if (historyOpen) selectVersion(headIndex);
    setHistoryOpen(!historyOpen);
  };

  return (
    <PcDynamicPage
      header={{
        title: pageTitle,
        showBack: true,
        forceBackTo: pathname.slice(0, pathname.lastIndexOf('/records/')),
        actionSection: (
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
            {versions.length > 1 && (
              <Button icon="history" design={ButtonDesign.Transparent} onClick={toggleHistory}>
                {t('data.history')}
              </Button>
            )}
          </div>
        ),
      }}
      showHideHeaderButton={false}
      headerContentPinnable={false}>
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
                    void confirmAction();
                  }}>
                  {t('data.start')}
                </Button>
              </BusyIndicator>
            </div>
          </div>
        </Dialog>,
        document.body
      )}
    </PcDynamicPage>
  );
};

export default RecordDetail;
