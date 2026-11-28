// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { Label, Option, Select } from '@ui5/webcomponents-react';
import { type SelectBlock } from '@/models/pages';
import { resetPaging, setPageValue } from '@/pages/extension-pages/urlState';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

export const SelectBlockView: React.FC<{ block: SelectBlock; urlState: UrlState }> = ({
  block,
  urlState,
}) => {
  const id = `page-input-${block.key}`;
  return (
    <div className="flex flex-col gap-1">
      <Label for={id}>{block.label}</Label>
      <Select
        id={id}
        accessibleName={block.label}
        onChange={event => {
          const value = event.detail.selectedOption.dataset.value ?? '';
          urlState.update(params => {
            setPageValue(params, block.key, value);
            // What the tables show changes with the input; their old page may not exist.
            resetPaging(params);
          });
        }}>
        {block.options.map(option => (
          <Option
            key={option.value}
            data-value={option.value}
            selected={option.value === block.value}>
            {option.label}
          </Option>
        ))}
      </Select>
    </div>
  );
};
