// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { useDispatch } from 'react-redux';
import { Button, ButtonDesign } from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/begin';
import { type StartWorkflowBlock } from '@/models/pages';
import { postRequest } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';
import { useSelectUiLoading } from '@/store/ui/selectors';

/** A button that starts a workflow. The start dialog in the header opens its first task. */
export const StartWorkflowBlockView: React.FC<{ block: StartWorkflowBlock }> = ({ block }) => {
  const dispatch = useDispatch();
  const starting = !!useSelectUiLoading(WeDataKey.START_WORKFLOW, 'POST');
  return (
    <div>
      <Button
        icon="begin"
        design={ButtonDesign.Emphasized}
        disabled={starting}
        onClick={() => {
          if (!starting) dispatch(postRequest(WeDataKey.START_WORKFLOW, { name: block.workflow }));
        }}>
        {block.label}
      </Button>
    </div>
  );
};
