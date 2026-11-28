// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { Input, Label } from '@ui5/webcomponents-react';
import { type TextBlock } from '@/models/pages';
import { resetPaging, setPageValue } from '@/pages/extension-pages/urlState';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

export const TextBlockView: React.FC<{ block: TextBlock; urlState: UrlState }> = ({
  block,
  urlState,
}) => {
  const id = `page-input-${block.key}`;
  return (
    <div className="flex flex-col gap-1">
      <Label for={id}>{block.label}</Label>
      <Input
        id={id}
        accessibleName={block.label}
        value={block.value}
        maxlength={block.max_length}
        // Fires when the user leaves the field or presses Enter, not with every key.
        onChange={event => {
          const value = event.target.value ?? '';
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
