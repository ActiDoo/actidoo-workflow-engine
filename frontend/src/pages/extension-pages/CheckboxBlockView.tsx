// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { CheckBox } from '@ui5/webcomponents-react';
import { type CheckboxBlock } from '@/models/pages';
import { resetPaging, setPageValue } from '@/pages/extension-pages/urlState';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

export const CheckboxBlockView: React.FC<{ block: CheckboxBlock; urlState: UrlState }> = ({
  block,
  urlState,
}) => (
  <CheckBox
    // Takes back the room the component leaves before its box: the box starts where a
    // field would.
    className="-ml-[0.6875rem]"
    text={block.label}
    checked={block.value}
    onChange={event => {
      // Off is written out as well: the page may have the box on by default.
      const value = event.target.checked ? 'true' : 'false';
      urlState.update(params => {
        setPageValue(params, block.key, value);
        // What the tables show changes with the input; their old page may not exist.
        resetPaging(params);
      });
    }}
  />
);
