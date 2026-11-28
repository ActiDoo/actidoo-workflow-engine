// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { Tab, TabContainer } from '@ui5/webcomponents-react';
import { type TabsBlock } from '@/models/pages';
import { setPageValue } from '@/pages/extension-pages/urlState';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

/**
 * A row of tabs. The tab in effect is an input of the page: the page answers with the
 * blocks of that tab, which follow this one.
 */
export const TabsBlockView: React.FC<{ block: TabsBlock; urlState: UrlState }> = ({
  block,
  urlState,
}) => (
  <TabContainer
    // Only the row of tabs: what a tab shows are the blocks below.
    collapsed
    fixed
    onTabSelect={event => {
      const value = event.detail.tab.dataset.value ?? '';
      urlState.update(params => {
        setPageValue(params, block.key, value);
      });
    }}>
    {block.options.map(option => (
      <Tab
        key={option.value}
        data-value={option.value}
        text={option.label}
        selected={option.value === block.value}
      />
    ))}
  </TabContainer>
);
