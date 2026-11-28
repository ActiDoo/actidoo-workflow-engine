// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useId, useState } from 'react';
import { Icon } from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/navigation-down-arrow';
import '@ui5/webcomponents-icons/dist/navigation-right-arrow';
import { type ExpanderBlock } from '@/models/pages';

/**
 * A section the user opens and closes. The page says how it starts; from then on the
 * user decides, also while the page is rendered again for a changed input.
 */
export const ExpanderBlockView: React.FC<{ block: ExpanderBlock; children: React.ReactNode }> = ({
  block,
  children,
}) => {
  const [open, setOpen] = useState(block.expanded);
  const contentId = useId();
  return (
    // No box of its own: like an input it stands on the page, in line with what is around it.
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        className="flex cursor-pointer items-center gap-2 border-0 bg-transparent p-0 text-left font-bold text-brand-primary hover:text-brand-primary-strong"
        onClick={() => {
          setOpen(now => !now);
        }}>
        <Icon
          name={open ? 'navigation-down-arrow' : 'navigation-right-arrow'}
          className="!h-3 !w-3 !text-inherit"
        />
        {block.label}
      </button>
      {/* A closed section draws nothing, so nothing in it loads or takes the focus. */}
      {open ? (
        <div id={contentId} className="pt-4">
          {children}
        </div>
      ) : null}
    </div>
  );
};
