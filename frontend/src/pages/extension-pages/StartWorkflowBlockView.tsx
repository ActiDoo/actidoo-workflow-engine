// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { useDispatch } from 'react-redux';
import { Button, ButtonDesign } from '@ui5/webcomponents-react';
import '@ui5/webcomponents-icons/dist/begin';
import { type StartWorkflowBlock } from '@/models/pages';
import { postRequest } from '@/store/generic-data/actions';
import { WeDataKey } from '@/store/generic-data/setup';

/** A button that starts a workflow. The start dialog in the header opens its first task. */
export const StartWorkflowBlockView: React.FC<{ block: StartWorkflowBlock }> = ({ block }) => {
  const dispatch = useDispatch();
  return (
    <div>
      <Button
        icon="begin"
        design={ButtonDesign.Emphasized}
        onClick={() => {
          dispatch(postRequest(WeDataKey.START_WORKFLOW, { name: block.workflow }));
        }}>
        {block.label}
      </Button>
    </div>
  );
};
