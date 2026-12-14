// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React from 'react';
import { MessageStrip, MessageStripDesign, Title, TitleLevel } from '@ui5/webcomponents-react';
import { useTranslation } from '@/i18n';
import {
  type ChartBlock,
  type CheckboxBlock,
  type DateBlock,
  type KeyFigureBlock,
  type PageBlock,
  type PageResponse,
  type SelectBlock,
  type TextBlock,
} from '@/models/pages';
import { ChartBlockView } from '@/pages/extension-pages/ChartBlockView';
import { CheckboxBlockView } from '@/pages/extension-pages/CheckboxBlockView';
import { DateBlockView } from '@/pages/extension-pages/DateBlockView';
import { ExpanderBlockView } from '@/pages/extension-pages/ExpanderBlockView';
import { KeyFigureBlockView } from '@/pages/extension-pages/KeyFigureBlockView';
import { SelectBlockView } from '@/pages/extension-pages/SelectBlockView';
import { StartWorkflowBlockView } from '@/pages/extension-pages/StartWorkflowBlockView';
import { CurrentRecordView } from '@/pages/extension-pages/RecordDetail';
import { TableBlockView } from '@/pages/extension-pages/TableBlockView';
import { TabsBlockView } from '@/pages/extension-pages/TabsBlockView';
import { TaskFormBlockView } from '@/pages/extension-pages/TaskFormBlockView';
import { TextBlockView } from '@/pages/extension-pages/TextBlockView';
import { TimelineBlockView } from '@/pages/extension-pages/TimelineBlockView';
import { type UrlState } from '@/pages/extension-pages/useUrlState';

interface Props {
  pageName: string;
  blocks: PageResponse['blocks'];
  urlState: UrlState;
}

type InputBlock = SelectBlock | TextBlock | DateBlock | CheckboxBlock;

// Inputs that follow one another share a row, and so do key figures.
const rowOf = (block: PageResponse['blocks'][number]): 'inputs' | 'figures' | undefined => {
  if (['select', 'text', 'date', 'checkbox'].includes(block.type)) return 'inputs';
  return block.type === 'key_figure' ? 'figures' : undefined;
};

const InputView: React.FC<{ block: InputBlock; urlState: UrlState }> = ({ block, urlState }) => {
  switch (block.type) {
    case 'text':
      return <TextBlockView block={block} urlState={urlState} />;
    case 'date':
      return <DateBlockView block={block} urlState={urlState} />;
    case 'checkbox':
      return <CheckboxBlockView block={block} urlState={urlState} />;
    default:
      return <SelectBlockView block={block} urlState={urlState} />;
  }
};

// Tells a key figure or a chart from another one that takes its place, so that it never
// shows the other one's values. The parameters are left out: while they change, the
// block stays and shows its previous values until the new ones arrive.
const aggregateKey = (place: number, block: KeyFigureBlock | ChartBlock): string =>
  JSON.stringify([
    place,
    block.source,
    block.measure,
    block.field,
    block.type === 'chart' ? [block.group_by, block.bucket, block.title] : block.label,
  ]);

export const BlockList: React.FC<Props> = ({ pageName, blocks, urlState }) => {
  const { t } = useTranslation();
  const rendered: React.ReactNode[] = [];

  blocks.forEach((unknownBlock, index) => {
    const row = rowOf(unknownBlock);
    if (row) {
      if (index > 0 && rowOf(blocks[index - 1]) === row) return;
      const members = [];
      for (let next = index; next < blocks.length && rowOf(blocks[next]) === row; next++) {
        members.push(blocks[next]);
      }
      rendered.push(
        <div key={`${row}-${index}`} className="flex flex-wrap items-end gap-4">
          {members.map((member, position) =>
            row === 'inputs' ? (
              <InputView
                key={(member as InputBlock).key}
                block={member as InputBlock}
                urlState={urlState}
              />
            ) : (
              <KeyFigureBlockView
                key={aggregateKey(position, member as KeyFigureBlock)}
                pageName={pageName}
                block={member as KeyFigureBlock}
              />
            )
          )}
        </div>
      );
      return;
    }

    const block = unknownBlock as PageBlock;
    switch (block.type) {
      case 'current_record':
        rendered.push(
          <CurrentRecordView key={`current-${index}`} pageName={pageName} block={block} />
        );
        break;
      case 'table':
        // Remounted with its parameters: the search field then starts from the address again.
        rendered.push(
          <TableBlockView
            key={JSON.stringify([block.key, block.source, block.params])}
            pageName={pageName}
            block={block}
            urlState={urlState}
          />
        );
        break;
      case 'tabs':
        rendered.push(
          <TabsBlockView key={`tabs-${block.key}`} block={block} urlState={urlState} />
        );
        break;
      case 'heading':
        rendered.push(
          <Title key={`heading-${index}`} level={TitleLevel.H4}>
            {block.text}
          </Title>
        );
        break;
      case 'paragraph':
        rendered.push(
          // Line breaks of the text are kept; nothing in it is read as markup.
          <p key={`paragraph-${index}`} className="mb-0 whitespace-pre-line text-text-default">
            {block.text}
          </p>
        );
        break;
      case 'expander':
        rendered.push(
          // Kept by its place and label, so it stays as the user left it when the page renders again.
          <ExpanderBlockView key={`expander-${index}-${block.label}`} block={block}>
            <BlockList pageName={pageName} blocks={block.blocks} urlState={urlState} />
          </ExpanderBlockView>
        );
        break;
      case 'chart':
        rendered.push(
          <ChartBlockView key={aggregateKey(index, block)} pageName={pageName} block={block} />
        );
        break;
      case 'columns':
        rendered.push(
          // Side by side, each as wide as its share. Where there is no room for that, a
          // column keeps a width one can read and the others move below it.
          <div key={`columns-${index}`} className="flex flex-wrap gap-6">
            {block.columns.map((column, position) => (
              <div
                key={position}
                style={{
                  flex: `${block.widths?.[position] ?? 1} 1 0`,
                  minWidth: 'min(100%, 20rem)',
                }}>
                <BlockList pageName={pageName} blocks={column} urlState={urlState} />
              </div>
            ))}
          </div>
        );
        break;
      case 'timeline':
        rendered.push(
          <TimelineBlockView key={`timeline-${index}`} pageName={pageName} block={block} />
        );
        break;
      case 'start_workflow':
        rendered.push(<StartWorkflowBlockView key={`start-${block.workflow}`} block={block} />);
        break;
      case 'task_form':
        // Remounted per task, so the form of one task never stands in for another.
        rendered.push(
          <TaskFormBlockView key={`form-${block.form.task}`} pageName={pageName} block={block} />
        );
        break;
      default:
        // A block this bundle does not know: the backend is ahead of an open tab.
        rendered.push(
          <MessageStrip
            key={`unknown-${index}`}
            design={MessageStripDesign.Information}
            hideCloseButton={true}>
            {t('pages.unknownBlock')}
          </MessageStrip>
        );
    }
  });

  return <div className="flex min-w-0 flex-col gap-6">{rendered}</div>;
};
