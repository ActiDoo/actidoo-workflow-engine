// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { Title, TitleLevel } from '@ui5/webcomponents-react';
import { type TaskFormBlock } from '@/models/pages';
import { CompletedFormView } from '@/pages/extension-pages/CompletedFormView';

export const TaskFormBlockView: React.FC<{ pageName: string; block: TaskFormBlock }> = ({
  pageName,
  block,
}) => (
  <div>
    {block.title ? (
      <Title level={TitleLevel.H5} className="mb-2">
        {block.title}
      </Title>
    ) : null}
    <CompletedFormView pageName={pageName} form={block.form} />
  </div>
);
