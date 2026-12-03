// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

import React, { useEffect, useState } from 'react';
import {
  BusyIndicator,
  Button,
  ButtonDesign,
  CheckBox,
  MessageStrip,
  MessageStripDesign,
  TextArea,
} from '@ui5/webcomponents-react';

import '@ui5/webcomponents-icons/dist/syntax';
import '@ui5/webcomponents-icons/dist/edit';
import '@ui5/webcomponents-icons/dist/tree';
import '@ui5/webcomponents-icons/dist/expand-all';
import '@ui5/webcomponents-icons/dist/collapse-all';
import { useDispatch, useSelector } from 'react-redux';
import { WeDataKey } from '@/store/generic-data/setup';
import { postRequest } from '@/store/generic-data/actions';
import { State } from '@/store';
import { WeEmptySection } from '@/utils/components/WeEmptySection';
import { handleResponse } from '@/services/HelperService';
import { useSelectUiLoading } from '@/store/ui/selectors';
import { useTranslation } from '@/i18n';
import { WeJsonTree } from '@/utils/components/WeJsonTree';

interface AdminJsonSchemaSectionProps {
  taskId?: string;
  data?: object;
  showEmptyResults: boolean;
  onShowEmptyResultsChange: (show: boolean) => void;
}

const isObject = (data: unknown): data is Record<string, unknown> =>
  data !== null && typeof data === 'object' && !Array.isArray(data);

const isEmptyResult = ([key, value]: [string, unknown]): boolean =>
  key.startsWith('result_') && value === null;

const withoutEmptyResults = (data: unknown): unknown =>
  isObject(data)
    ? Object.fromEntries(Object.entries(data).filter(entry => !isEmptyResult(entry)))
    : data;

const hasEmptyResults = (data: unknown): boolean =>
  isObject(data) && Object.entries(data).some(isEmptyResult);

const WeEditableDataSection: React.FC<AdminJsonSchemaSectionProps> = props => {
  const { t } = useTranslation();
  const dispatch = useDispatch();
  const replaceTaskData = useSelector(
    (state: State) => state.data[WeDataKey.ADMIN_REPLACE_TASK_DATA]
  );
  const saveLoadingState = useSelectUiLoading(WeDataKey.ADMIN_REPLACE_TASK_DATA, 'POST');
  const getJsonString = (): string => JSON.stringify(props?.data ?? {}, undefined, 2);

  const [value, setValue] = useState(getJsonString());
  const [showError, setShowError] = useState(false);
  const [showTree, setShowTree] = useState(true);
  const [tree, setTree] = useState({ expanded: true, version: 0 });

  useEffect(() => {
    handleResponse(
      dispatch,
      WeDataKey.ADMIN_REPLACE_TASK_DATA,
      replaceTaskData?.postResponse,
      t('editableData.saveSuccess'),
      t('editableData.saveError')
    );
  }, [replaceTaskData?.postResponse]);

  useEffect(() => {
    setValue(getJsonString());
    setShowError(false);
    setShowTree(true);
  }, [props?.data]);

  const handleSaveChanges = (): void => {
    dispatch(
      postRequest(WeDataKey.ADMIN_REPLACE_TASK_DATA, {
        task_id: props.taskId,
        data: JSON.parse(value),
      })
    );
  };

  const validateValue = (val?: string): void => {
    try {
      JSON.parse(val ?? '');
      setShowError(false);
    } catch (e) {
      setShowError(true);
    }
  };

  const setAllExpanded = (expanded: boolean): void => {
    setTree(current => ({ expanded, version: current.version + 1 }));
  };

  const handleReset = (): void => {
    setValue(getJsonString());
    setShowError(false);
  };

  const treeData: unknown = showTree ? JSON.parse(value) : null;

  return props?.data && Object.keys(props.data).length > 0 ? (
    <>
      {showTree ? (
        <>
          <div className="flex justify-end mt-2 gap-2">
            <Button
              icon="expand-all"
              design={ButtonDesign.Transparent}
              tooltip={t('editableData.expandAll')}
              accessibleName={t('editableData.expandAll')}
              onClick={() => {
                setAllExpanded(true);
              }}
            />
            <Button
              icon="collapse-all"
              design={ButtonDesign.Transparent}
              tooltip={t('editableData.collapseAll')}
              accessibleName={t('editableData.collapseAll')}
              onClick={() => {
                setAllExpanded(false);
              }}
            />
          </div>
          <WeJsonTree
            key={tree.version}
            expanded={tree.expanded}
            data={props.showEmptyResults ? treeData : withoutEmptyResults(treeData)}
          />
          <div className="flex items-center justify-end mt-2 gap-2">
            {hasEmptyResults(treeData) ? (
              <CheckBox
                className="mr-auto"
                text={t('editableData.showEmptyResults')}
                title={t('editableData.showEmptyResultsTooltip')}
                checked={props.showEmptyResults}
                onChange={event => {
                  props.onShowEmptyResultsChange(event.currentTarget?.checked ?? false);
                }}
              />
            ) : null}
            <Button
              icon="edit"
              design={ButtonDesign.Transparent}
              onClick={() => {
                setShowTree(false);
              }}>
              {t('editableData.editJson')}
            </Button>
          </div>
        </>
      ) : (
        <>
          <TextArea
            className="mt-2"
            rows={20}
            value={value}
            onInput={e => {
              validateValue(e.target.value);
              setValue(e.target.value ?? '');
            }}
          />
          <div className="flex justify-end mt-2 gap-2">
            {showError ? (
              <MessageStrip
                design={MessageStripDesign.Warning}
                hideCloseButton
                className="max-w-[400px]">
                {t('editableData.noValidJson')}
              </MessageStrip>
            ) : null}
            <Button
              icon="tree"
              disabled={showError}
              design={ButtonDesign.Transparent}
              onClick={() => {
                setShowTree(true);
              }}>
              {t('editableData.treeView')}
            </Button>
            <Button
              disabled={getJsonString() === value}
              design={ButtonDesign.Transparent}
              onClick={() => {
                handleReset();
              }}>
              {t('editableData.reset')}
            </Button>
            <BusyIndicator active={saveLoadingState} delay={0} className="text-white">
              <Button
                // eslint-disable-next-line @typescript-eslint/prefer-nullish-coalescing -- logical OR between booleans
                disabled={saveLoadingState || showError}
                design={ButtonDesign.Emphasized}
                onClick={() => {
                  handleSaveChanges();
                }}>
                {t('editableData.saveChanges')}
              </Button>
            </BusyIndicator>
          </div>
        </>
      )}
    </>
  ) : (
    <div className="bg-neutral-50">
      <WeEmptySection
        icon="syntax"
        title={t('common.messages.noDataDefined')}
        text={t('common.messages.objectIsEmpty')}
      />
    </div>
  );
};
export default WeEditableDataSection;
