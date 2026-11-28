// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useMemo } from 'react';
import { RJSFSchema, UiSchema } from '@rjsf/utils';
import { BusyIndicator, MessageStrip, MessageStripDesign } from '@ui5/webcomponents-react';
import _ from 'lodash';
import { environment } from '@/environment';
import { useTranslation } from '@/i18n';
import { type TaskFormReference, type TaskFormResponse } from '@/models/pages';
import { usePagesQuery } from '@/pages/extension-pages/usePagesQuery';
import TaskForm from '@/rjsf-customs/components/TaskForm';
import { changeRequiredDefinitionForFieldsWithHideIfDefinition } from '@/services/FeelService';

interface Props {
  pageName: string;
  form: TaskFormReference;
}

const formPath = (pageName: string, form: TaskFormReference): string =>
  `user/pages/${encodeURIComponent(pageName)}/sources/${encodeURIComponent(
    form.source
  )}/instances/${form.instance}/tasks/${form.task}`;

/** The form of a completed user task as it was submitted, for reading only. */
export const CompletedFormView: React.FC<Props> = ({ pageName, form }) => {
  const { t } = useTranslation();
  const params = JSON.stringify(form.params);
  const loaded = usePagesQuery<TaskFormResponse>(
    [pageName, 'form', form.source, form.instance, form.task],
    `${formPath(pageName, form)}/form`,
    { params }
  );

  const schemas = useMemo(() => {
    if (!loaded.data) return null;
    const schema = _.cloneDeep(loaded.data.jsonschema) as RJSFSchema;
    const uiSchema = _.cloneDeep(loaded.data.uischema) as UiSchema;
    changeRequiredDefinitionForFieldsWithHideIfDefinition(schema, uiSchema);
    return { schema, uiSchema };
  }, [loaded.data]);

  if (loaded.isError) {
    return (
      <MessageStrip design={MessageStripDesign.Negative} hideCloseButton={true}>
        {t('pages.formUnavailable')}
      </MessageStrip>
    );
  }
  if (!loaded.data || !schemas) return <BusyIndicator active delay={0} />;

  return (
    <div className="bg-white pt-2 px-6 pc-form pb-6">
      <TaskForm
        formData={loaded.data.data}
        className="max-w-7xl"
        disabled={true}
        schema={schemas.schema}
        uiSchema={schemas.uiSchema}
        showErrorList={false}
        formContext={{
          formData: loaded.data.data,
          schema: loaded.data.jsonschema,
          uiSchema: loaded.data.uischema,
          taskId: loaded.data.task_id,
          // Files of the form are fetched through the page, which checks the access again.
          fileUrl: (file: { hash?: string | null }) =>
            `${environment.pagesApiUrl}${formPath(pageName, form)}/attachments/${String(
              file.hash
            )}?params=${encodeURIComponent(params)}`,
        }}
      />
    </div>
  );
};
