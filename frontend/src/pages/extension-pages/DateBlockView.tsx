// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { DatePicker, Label } from '@ui5/webcomponents-react';
import { type DateBlock } from '@/models/pages';
import { resetPaging, setPageValue } from '@/pages/extension-pages/urlState';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

export const DateBlockView: React.FC<{ block: DateBlock; urlState: UrlState }> = ({
  block,
  urlState,
}) => {
  const id = `page-input-${block.key}`;
  return (
    <div className="flex flex-col gap-1">
      <Label for={id}>{block.label}</Label>
      <DatePicker
        id={id}
        accessibleName={block.label}
        // The day travels as it is written in the address: year, month, day.
        formatPattern="yyyy-MM-dd"
        value={block.value ?? ''}
        onChange={event => {
          if (!event.detail.valid) return;
          const value = event.detail.value;
          urlState.update(params => {
            setPageValue(params, block.key, value);
            // What the tables show changes with the input; their old page may not exist.
            resetPaging(params);
          });
        }}
      />
    </div>
  );
};
