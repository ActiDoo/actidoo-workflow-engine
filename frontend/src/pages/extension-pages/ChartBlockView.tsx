// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 ActiDoo GmbH

import React, { useEffect, useId, useRef, useState } from 'react';
import { line as lineThrough, scaleLinear } from 'd3';
import { Title, TitleLevel } from '@ui5/webcomponents-react';
import { useTranslation } from '@/i18n';
import { type ChartBlock } from '@/models/pages';
import { axisFormatter, formatBucket, formatGroup } from '@/pages/extension-pages/chartFormat';
import { useAggregate } from '@/pages/extension-pages/useAggregate';
import { isBehind } from '@/pages/extension-pages/usePagesQuery';
import { formatDataNumber } from '@/utils/format/formatNumber';

// One group of the chart, written out for the reader.
interface Point {
  // The group in full, and as short as an axis needs it.
  name: string;
  tick: string;
  value: number | null;
  written: string;
}

/**
 * A chart with one value per group of records. Groups of a field are ranked bars with
 * their values beside them; spans of time are columns or a line over a time axis.
 */
export const ChartBlockView: React.FC<{ pageName: string; block: ChartBlock }> = ({
  pageName,
  block,
}) => {
  const { t, language } = useTranslation();
  const aggregate = useAggregate(pageName, block);
  const { data } = aggregate;
  const { bucket } = block;
  // The title names the chart for who has it read out.
  const titleId = useId();
  const labelledBy = block.title ? titleId : undefined;
  const behind = isBehind(data);

  let chart: React.ReactNode = null;
  if (aggregate.isError) {
    chart = <p className="text-sm text-text-subtle">{t('pages.chart.error')}</p>;
  } else if (data && data.groups.length === 0) {
    chart = <p className="text-sm text-text-subtle">{t('pages.chart.empty')}</p>;
  } else if (data) {
    const points = data.groups.map(({ group, value }): Point => {
      const name = String(group);
      return {
        name: bucket
          ? formatBucket(bucket, name, language, 'long')
          : formatGroup(group, data.group_type, language, t, data.group_values),
        tick: bucket ? formatBucket(bucket, name, language, 'short') : '',
        value,
        // The average of no records is unknown.
        written: value === null ? '–' : formatDataNumber(value, data.value_format, language),
      };
    });
    chart = bucket ? (
      <TimeChart
        labelledBy={labelledBy}
        line={block.kind === 'line'}
        points={points}
        whole={data.value_type === 'number'}
        ticksFor={reach => axisFormatter(data.value_format, language, reach)}
      />
    ) : (
      <RankedBars labelledBy={labelledBy} points={points} />
    );
  }

  return (
    // On a surface of its own, like a key figure.
    <div className="rounded border border-border-subtle bg-neutral-0 p-4">
      {block.title ? (
        <Title id={titleId} level={TitleLevel.H5} className={behind ? 'mb-1' : 'mb-3'}>
          {block.title}
        </Title>
      ) : null}
      {behind ? (
        <p className="mb-3 text-sm text-text-subtle">{t('pages.aggregate.behind')}</p>
      ) : null}
      {/* While a changed chart loads, the previous one stays, dimmed. */}
      <div className={aggregate.isFetching ? 'opacity-60' : ''}>{chart}</div>
      {data?.more ? (
        <p className="mt-2 text-sm text-text-subtle">
          {t(bucket ? 'pages.chart.moreBuckets' : 'pages.chart.moreGroups')}
        </p>
      ) : null}
    </div>
  );
};

/** One bar per group on a common baseline, the highest first, each with its value. */
const RankedBars: React.FC<{ labelledBy?: string; points: Point[] }> = ({ labelledBy, points }) => {
  const values = points.map(point => point.value ?? 0);
  const minimum = Math.min(0, ...values);
  const span = Math.max(0, ...values) - minimum || 1;
  const zero = (-minimum / span) * 100;
  const widest = Math.max(...points.map(point => point.written.length));
  return (
    <table
      aria-labelledby={labelledBy}
      className="w-full table-fixed border-separate border-spacing-y-1.5 text-sm text-text-default">
      <colgroup>
        <col className="w-[30%]" />
        <col />
        <col style={{ width: `${widest + 2}ch` }} />
      </colgroup>
      <tbody>
        {points.map((point, index) => (
          <tr key={index} className="hover:bg-neutral-50">
            <th scope="row" title={point.name} className="truncate pr-3 text-left font-normal">
              {point.name}
            </th>
            <td>
              <div className="relative h-4" aria-hidden="true">
                {minimum < 0 && (
                  <div
                    className="absolute inset-y-0 border-l border-neutral-400"
                    style={{ left: `${zero}%` }}
                  />
                )}
                <div
                  className={`absolute h-full bg-brand-primary ${
                    (point.value ?? 0) < 0 ? 'rounded-l' : 'rounded-r'
                  }`}
                  style={{
                    left: `${zero + (Math.min(0, point.value ?? 0) / span) * 100}%`,
                    width: `${(Math.abs(point.value ?? 0) / span) * 100}%`,
                  }}
                />
              </div>
            </td>
            <td className="whitespace-nowrap text-right tabular-nums">{point.written}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
};

const PLOT_HEIGHT = 200;
const MARGIN = { top: 12, right: 12, bottom: 28 };
// The width a character of an axis label takes, roughly.
const CHARACTER = 7;

// A column: square at the baseline, rounded at the end that carries the value.
const columnPath = (x: number, width: number, baseline: number, end: number): string => {
  const radius = Math.min(4, width / 2, Math.abs(end - baseline));
  const turn = end < baseline ? radius : -radius;
  return (
    `M${x},${baseline}V${end + turn}Q${x},${end} ${x + radius},${end}` +
    `H${x + width - radius}Q${x + width},${end} ${x + width},${end + turn}V${baseline}Z`
  );
};

/** Spans of time from left to right: a column per span, or a line through them. */
const TimeChart: React.FC<{
  labelledBy?: string;
  line: boolean;
  points: Point[];
  // Whether the values are whole numbers, so the axis shows no halves.
  whole: boolean;
  ticksFor: (reach: number) => Intl.NumberFormat;
}> = ({ labelledBy, line, points, whole, ticksFor }) => {
  const container = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  // The span under the pointer.
  const [pointed, setPointed] = useState<number | null>(null);

  useEffect(() => {
    if (!container.current) return undefined;
    const observer = new ResizeObserver(([entry]) => {
      setWidth(entry.contentRect.width);
    });
    observer.observe(container.current);
    return () => {
      observer.disconnect();
    };
  }, []);

  const values = points.map(point => point.value ?? 0);
  const y = scaleLinear()
    .domain([Math.min(0, ...values), Math.max(0, ...values) || 1])
    .nice(4)
    .range([PLOT_HEIGHT, 0]);
  const ticks = y.ticks(4).filter(tick => !whole || Number.isInteger(tick));
  const tickFormat = ticksFor(Math.max(...y.domain().map(Math.abs)));
  const tickLabels = ticks.map(tick => tickFormat.format(tick));

  const left = Math.max(...tickLabels.map(label => label.length)) * CHARACTER + 12;
  const inner = Math.max(0, width - left - MARGIN.right);
  const step = inner / points.length;
  const center = (index: number): number => index * step + step / 2;
  // As many labels as fit side by side, counted back from the most recent span.
  const labelWidth = Math.max(...points.map(point => point.tick.length)) * CHARACTER + 16;
  const every = Math.max(1, Math.ceil(labelWidth / step));
  const columnWidth = Math.max(1, Math.min(24, step - 2));

  const current = pointed !== null ? points[pointed] : undefined;
  const pointAt = (clientX: number, box: DOMRect): void => {
    setPointed(Math.min(points.length - 1, Math.max(0, Math.floor((clientX - box.left) / step))));
  };

  return (
    <div ref={container} role="figure" aria-labelledby={labelledBy} className="relative">
      {width > 0 ? (
        <svg
          width={width}
          height={MARGIN.top + PLOT_HEIGHT + MARGIN.bottom}
          className="block text-xs"
          aria-hidden="true">
          <g transform={`translate(${left},${MARGIN.top})`}>
            {ticks.map((tick, index) => (
              <g key={tick} transform={`translate(0,${y(tick)})`}>
                <line
                  x2={inner}
                  className={tick === 0 ? 'stroke-neutral-400' : 'stroke-neutral-100'}
                />
                <text x={-8} dy="0.32em" textAnchor="end" className="fill-text-subtle tabular-nums">
                  {tickLabels[index]}
                </text>
              </g>
            ))}
            {points.map((point, index) =>
              (points.length - 1 - index) % every === 0 ? (
                <text
                  key={index}
                  x={center(index)}
                  y={PLOT_HEIGHT + 18}
                  textAnchor="middle"
                  className="fill-text-subtle">
                  {point.tick}
                </text>
              ) : null
            )}
            {line ? (
              <>
                {pointed !== null ? (
                  <line
                    x1={center(pointed)}
                    x2={center(pointed)}
                    y2={PLOT_HEIGHT}
                    className="stroke-neutral-400"
                  />
                ) : null}
                <path
                  d={
                    lineThrough<Point>()
                      .defined(point => point.value !== null)
                      .x((_, index) => center(index))
                      .y(point => y(point.value ?? 0))(points) ?? ''
                  }
                  fill="none"
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                  className="stroke-brand-primary"
                />
                {points.map((point, index) =>
                  // A dot per span while they are few, and always for the span pointed at.
                  point.value !== null && (points.length <= 31 || index === pointed) ? (
                    <circle
                      key={index}
                      cx={center(index)}
                      cy={y(point.value)}
                      r={4}
                      strokeWidth={2}
                      className="fill-brand-primary stroke-neutral-0"
                    />
                  ) : null
                )}
              </>
            ) : (
              points.map((point, index) =>
                point.value ? (
                  <path
                    key={index}
                    d={columnPath(
                      center(index) - columnWidth / 2,
                      columnWidth,
                      y(0),
                      y(point.value)
                    )}
                    className={index === pointed ? 'fill-brand-primary-soft' : 'fill-brand-primary'}
                  />
                ) : null
              )
            )}
            {/* The pointer only has to be over a span, not on its mark. */}
            <rect
              width={inner}
              height={PLOT_HEIGHT}
              fill="transparent"
              onPointerMove={event => {
                pointAt(event.clientX, event.currentTarget.getBoundingClientRect());
              }}
              onPointerDown={event => {
                pointAt(event.clientX, event.currentTarget.getBoundingClientRect());
              }}
              onPointerLeave={() => {
                setPointed(null);
              }}
            />
          </g>
        </svg>
      ) : null}
      {current && pointed !== null ? (
        <div
          className="pointer-events-none absolute whitespace-nowrap rounded border border-border-subtle bg-neutral-0 px-2 py-1 shadow"
          style={{
            left: left + center(pointed),
            top: MARGIN.top + y(current.value ?? 0) - 10,
            // Kept inside the chart at its edges.
            transform: `translate(${
              center(pointed) < 80 ? '0' : center(pointed) > inner - 80 ? '-100%' : '-50%'
            }, -100%)`,
          }}>
          <div className="text-sm font-semibold text-text-default">{current.written}</div>
          <div className="text-xs text-text-subtle">{current.name}</div>
        </div>
      ) : null}
      {/* The same values for who does not see the drawing or cannot point at it. */}
      <table aria-labelledby={labelledBy} className="sr-only">
        <tbody>
          {points.map((point, index) => (
            <tr key={index}>
              <th scope="row">{point.name}</th>
              <td>{point.written}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};
