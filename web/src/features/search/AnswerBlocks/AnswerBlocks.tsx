import React from 'react';
import type { SourceDocument } from '../../../api/types';
import { IconButton } from '../../../components/primitives/IconButton/IconButton';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { formatShortDate } from '../../../lib/formatDate';
import { cn } from '../../../lib/cn';
import { COPY_FAILED, copyText } from '../../../lib/copyText';
import {
  axisTicks,
  chartNotes,
  chartValue,
  formatMoney,
  formatNumber,
  type Block,
  type Cell,
  type ChartBlock,
  type Cites,
  type FactsBlock,
  type FigureBlock,
  type TableBlock,
  type TableColumn,
  type SvgBlock,
  type TimelineBlock,
} from '../blocks';
import styles from './AnswerBlocks.module.css';

interface CiteProps {
  sources: readonly SourceDocument[];
  onCite?: ((n: number) => void) | undefined;
  onPointCite?: ((n: number | null) => void) | undefined;
}

/** A numbered citation that opens its source and lights it in the notes, as the prose's own do. */
function CiteBadge({ n, sources, onCite, onPointCite }: CiteProps & { n: number }): React.ReactElement {
  const source = sources[n - 1];
  return (
    <button
      type="button"
      className={styles['cite']}
      aria-label={`Source ${n}${source?.title != null ? `: ${source.title}` : ''}`}
      onClick={() => onCite?.(n)}
      onPointerEnter={() => onPointCite?.(n)}
      onPointerLeave={() => onPointCite?.(null)}
      onFocus={() => onPointCite?.(n)}
      onBlur={() => onPointCite?.(null)}
    >
      {n}
    </button>
  );
}

function CiteList({ cites, ...rest }: CiteProps & { cites: Cites }): React.ReactElement | null {
  if (cites.length === 0) return null;
  return (
    <span className={styles['cites']}>
      {cites.map((n) => (
        <CiteBadge key={n} n={n} {...rest} />
      ))}
    </span>
  );
}

/** Text followed by its citations, the last word kept on the line of the badges after it. */
function WithCites({ text, cites, ...rest }: CiteProps & { text: string; cites: Cites }): React.ReactElement {
  if (cites.length === 0) return <>{text}</>;
  const cut = text.lastIndexOf(' ') + 1;
  return (
    <>
      {text.slice(0, cut)}
      <span className={styles['cites']}>
        {text.slice(cut)}
        {cites.map((n) => (
          <CiteBadge key={n} n={n} {...rest} />
        ))}
      </span>
    </>
  );
}

function sourceWords(cites: Cites): string {
  return cites.length === 0
    ? ''
    : cites.length === 1
      ? `, source ${cites[0]}`
      : `, sources ${cites.join(' and ')}`;
}

// ---------- figure ----------

/** The one value a "how much / when / how many" question asks for, at the size of a headline. */
export function AnswerFigure({
  block,
  ...cite
}: CiteProps & { block: FigureBlock }): React.ReactElement {
  return (
    <div className={styles['figure']}>
      <p className={styles['figure-label']}>
        <WithCites text={block.label} cites={block.cites} {...cite} />
      </p>
      <p className={styles['figure-value']}>{block.value}</p>
      {block.delta !== null && (
        <p className={styles['delta']}>
          {block.delta.tone !== 'flat' && (
            <Icon name={block.delta.tone === 'up' ? 'arrow-up' : 'arrow-down'} size="small" />
          )}
          {block.delta.text}
        </p>
      )}
    </div>
  );
}

// ---------- table ----------

function numeric(column: TableColumn): boolean {
  return column.kind === 'money' || column.kind === 'number';
}

function cellText(cell: Cell, column: TableColumn, currency: string | null): string {
  if (cell === null) return '—';
  if (typeof cell === 'number')
    return column.kind === 'money' && currency !== null
      ? formatMoney(cell, currency)
      : formatNumber(cell);
  return column.kind === 'date' ? formatShortDate(cell) : cell;
}

function AnswerTable({ block, titleId, ...cite }: CiteProps & { block: TableBlock; titleId: string }): React.ReactElement {
  const hasCites = block.rows.some((row) => row.cites.length > 0);
  return (
    <div className={cn(styles['table-box'], block.columns.length > 2 && styles['reflow'])}>
      <table className={styles['table']} aria-labelledby={block.title !== null ? titleId : undefined}>
        <thead>
          <tr>
            {block.columns.map((column, i) => (
              <th key={i} scope="col" className={cn(numeric(column) && styles['num'])}>
                {column.label}
              </th>
            ))}
            {hasCites && (
              <th scope="col" className={styles['cite-col']}>
                <span className="visually-hidden">Source</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, r) => (
            <tr key={r}>
              {row.cells.map((cell, i) => {
                const column = block.columns[i]!;
                return (
                  <td
                    key={i}
                    data-label={column.label}
                    className={cn(numeric(column) && styles['num'])}
                  >
                    {cellText(cell, column, block.currency)}
                  </td>
                );
              })}
              {hasCites && (
                <td className={styles['cite-col']}>
                  <CiteList cites={row.cites} {...cite} />
                </td>
              )}
            </tr>
          ))}
        </tbody>
        {block.total !== null && (
          <tfoot>
            <tr>
              {block.columns.map((column, i) => {
                const sum = block.total!.sums[i];
                const shown =
                  i === 0
                    ? block.total!.label
                    : sum != null
                      ? cellText(sum, column, block.currency)
                      : '';
                return i === 0 ? (
                  <th key={i} scope="row">
                    {shown}
                  </th>
                ) : (
                  <td
                    key={i}
                    data-label={column.label}
                    className={cn(numeric(column) && styles['num'], sum == null && styles['blank'])}
                  >
                    {shown}
                  </td>
                );
              })}
              {hasCites && <td className={styles['cite-col']} />}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

// ---------- chart ----------

/** The width the element is drawn at, followed as it changes. */
function useWidth(ref: React.RefObject<HTMLElement | null>, fallback: number): number {
  const [width, setWidth] = React.useState(fallback);
  React.useLayoutEffect(() => {
    const element = ref.current;
    if (element === null) return undefined;
    setWidth(element.getBoundingClientRect().width || fallback);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => {
      if (entry !== undefined && entry.contentRect.width > 0) setWidth(entry.contentRect.width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, fallback]);
  return width;
}

// The plot's geometry in CSS pixels; text sizes stay the type scale's, whatever the width.
const PLOT_HEIGHT = 184;
const TOP = 22;
const BOTTOM = 28;
const AXIS = 52;
const BAR_MAX = 34;
const BAR_RADIUS = 4;
const LABEL_MIN_STRIDE = 34;
const NARROW = 480;
const GAP_MARK = 14;

/** A bar with its top corners rounded, standing on the baseline. */
function barPath(x: number, y: number, w: number, h: number): string {
  const r = Math.min(BAR_RADIUS, w / 2, h);
  return `M${x} ${y + h}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + w - r}Q${x + w} ${y} ${x + w} ${y + r}V${y + h}Z`;
}

function AnswerChart({ block, titleId, ...cite }: CiteProps & { block: ChartBlock; titleId: string }): React.ReactElement {
  const box = React.useRef<HTMLDivElement>(null);
  const width = useWidth(box, 640);
  const [active, setActive] = React.useState<number | null>(null);
  const horizontal = block.kind === 'bar' && width < NARROW;
  const read = block.points.filter((p) => !p.gap);
  const max = Math.max(...read.map((p) => p.value), block.average ?? 0);
  const min = block.kind === 'line' ? Math.min(0, ...read.map((p) => p.value)) : 0;
  const notes = chartNotes(block);
  // A point's value as words; a gap and an unfinished period say so, not only look it.
  const said = (p: ChartBlock['points'][number]): string =>
    p.gap
      ? 'no documents found'
      : `${chartValue(block, p.value)}${p.partial ? ', some amounts not confirmed' : ''}`;
  const ticks = axisTicks(max - min).map((t) => t + min);
  const top = ticks[ticks.length - 1] ?? max;
  const shown = active ?? block.highlight;

  const open = (i: number): void => {
    const n = block.points[i]?.cites[0];
    if (n !== undefined) cite.onCite?.(n);
  };
  const point = (i: number): React.HTMLAttributes<HTMLButtonElement> & { 'aria-label': string } => {
    const p = block.points[i]!;
    return {
      'aria-label': `${p.label}: ${said(p)}${sourceWords(p.cites)}`,
      onPointerEnter: () => {
        setActive(i);
        cite.onPointCite?.(p.cites[0] ?? null);
      },
      onPointerLeave: () => {
        setActive(null);
        cite.onPointCite?.(null);
      },
      onFocus: () => {
        setActive(i);
        cite.onPointCite?.(p.cites[0] ?? null);
      },
      onBlur: () => {
        setActive(null);
        cite.onPointCite?.(null);
      },
      onClick: () => open(i),
    };
  };

  const readout =
    active !== null ? (
      <span className={styles['readout']} aria-hidden="true">
        <span className={styles['readout-label']}>{block.points[active]!.label}</span>
        {said(block.points[active]!)}
      </span>
    ) : block.average !== null ? (
      <span className={styles['readout']}>
        <span className={styles['avg-key']} aria-hidden="true" />
        Average {chartValue(block, block.average)}
      </span>
    ) : null;

  let plot: React.ReactNode;
  if (horizontal) {
    plot = (
      <ol className={styles['hbars']}>
        {block.points.map((p, i) => (
          <li key={i}>
            <button
              type="button"
              className={cn(styles['hbar'], shown === i && styles['lit'], p.gap && styles['hbar-gap'])}
              {...point(i)}
            >
              <span className={styles['hbar-label']}>{p.label}</span>
              <span className={styles['hbar-track']}>
                {!p.gap && (
                  <span
                    className={cn(styles['hbar-fill'], p.partial && styles['hbar-partial'])}
                    style={{ width: `${(p.value / top) * 100}%` }}
                  />
                )}
                {block.average !== null && (
                  <span
                    className={styles['hbar-avg']}
                    style={{ left: `${(block.average / top) * 100}%` }}
                  />
                )}
              </span>
              <span className={styles['hbar-value']}>
                {p.gap ? 'None found' : `${p.partial ? '~' : ''}${chartValue(block, p.value, shown !== i)}`}
              </span>
            </button>
          </li>
        ))}
      </ol>
    );
  } else {
    const plotWidth = Math.max(0, width - AXIS);
    const stride = plotWidth / block.points.length;
    const every = Math.ceil(LABEL_MIN_STRIDE / stride);
    const y = (v: number): number =>
      TOP + PLOT_HEIGHT - ((v - min) / (top - min || 1)) * PLOT_HEIGHT;
    const cx = (i: number): number => AXIS + stride * (i + 0.5);
    const barWidth = Math.min(BAR_MAX, stride * 0.62);
    const height = TOP + PLOT_HEIGHT + BOTTOM;
    const labelled = (i: number): boolean =>
      block.kind === 'bar'
        ? stride >= LABEL_MIN_STRIDE || i === shown
        : i === 0 || i === block.points.length - 1 || i === shown;
    plot = (
      <div className={styles['plot']} style={{ height }}>
        <svg width={width} height={height} aria-hidden="true" className={styles['svg']}>
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={AXIS}
                x2={width}
                y1={y(t)}
                y2={y(t)}
                className={t === 0 ? styles['baseline'] : styles['grid']}
              />
              <text x={AXIS - 10} y={y(t)} dy="0.32em" textAnchor="end" className={styles['tick']}>
                {chartValue(block, t, true)}
              </text>
            </g>
          ))}
          {block.kind === 'bar' ? (
            block.points.map((p, i) =>
              p.gap ? (
                <line
                  key={i}
                  x1={cx(i)}
                  x2={cx(i)}
                  y1={y(min)}
                  y2={y(min) - GAP_MARK}
                  className={styles['gap-mark']}
                />
              ) : (
                <path
                  key={i}
                  d={barPath(cx(i) - barWidth / 2, y(p.value), barWidth, y(min) - y(p.value))}
                  className={cn(styles['bar'], p.partial && styles['bar-partial'], shown === i && styles['lit'])}
                />
              ),
            )
          ) : (
            <path
              d={block.points
                .map((p, i) => (p.gap ? '' : `${i === 0 || block.points[i - 1]!.gap ? 'M' : 'L'}${cx(i)} ${y(p.value)}`))
                .join('')}
              className={styles['line']}
            />
          )}
          {block.kind === 'line' &&
            block.points.map((p, i) =>
              p.gap ? (
                <line
                  key={i}
                  x1={cx(i)}
                  x2={cx(i)}
                  y1={y(min)}
                  y2={y(min) - GAP_MARK}
                  className={styles['gap-mark']}
                />
              ) : labelled(i) || p.partial || block.points[i - 1]?.gap || block.points[i + 1]?.gap ? (
                <circle
                  key={i}
                  cx={cx(i)}
                  cy={y(p.value)}
                  r={4}
                  className={cn(styles['dot'], p.partial && styles['dot-partial'], shown === i && styles['lit'])}
                />
              ) : null,
            )}
          {block.average !== null && (
            <line
              x1={AXIS}
              x2={width}
              y1={y(block.average)}
              y2={y(block.average)}
              className={styles['avg']}
            />
          )}
          {block.points.map((p, i) =>
            labelled(i) && !p.gap ? (
              <text
                key={i}
                x={cx(i)}
                y={y(p.value) - 8}
                textAnchor="middle"
                className={cn(styles['value'], shown === i && styles['value-lit'])}
              >
                {p.partial ? '~' : ''}
                {chartValue(block, p.value, shown !== i)}
              </text>
            ) : null,
          )}
          {block.points.map((p, i) =>
            i % every === 0 || i === shown ? (
              <text
                key={i}
                x={cx(i)}
                y={height - 8}
                textAnchor="middle"
                className={cn(styles['tick'], shown === i && styles['tick-lit'])}
              >
                {p.label}
              </text>
            ) : null,
          )}
        </svg>
        {block.points.map((_, i) => (
          <button
            key={i}
            type="button"
            className={styles['hit']}
            style={{
              left: AXIS + stride * i,
              width: stride,
              top: TOP,
              height: PLOT_HEIGHT + BOTTOM,
            }}
            {...point(i)}
          />
        ))}
      </div>
    );
  }

  return (
    <figure className={styles['chart']} ref={box}>
      <figcaption className={styles['chart-head']}>
        {block.title !== null && (
          <span id={titleId} className={styles['title']}>
            {block.title}
          </span>
        )}
        {readout}
      </figcaption>
      {plot}
      {notes.length > 0 && (
        <ul className={styles['chart-notes']}>
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      <table className="visually-hidden" aria-labelledby={block.title !== null ? titleId : undefined}>
        <thead>
          <tr>
            <th scope="col">Point</th>
            <th scope="col">Value</th>
            <th scope="col">Source</th>
          </tr>
        </thead>
        <tbody>
          {block.points.map((p, i) => (
            <tr key={i}>
              <th scope="row">{p.label}</th>
              <td>{said(p)}</td>
              <td>{p.cites.join(', ')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

// ---------- timeline ----------

function AnswerTimeline({
  block,
  ...cite
}: CiteProps & { block: TimelineBlock }): React.ReactElement {
  // A year the title already names, shared by every event, is not said again; each date then needs only day and month.
  const year = block.events[0]?.date.slice(0, 4) ?? '';
  const oneYear = block.title?.includes(year) === true && block.events.every((e) => e.date.startsWith(year));
  return (
    <ol className={styles['timeline']}>
      {block.events.map((event, i) => (
        <li key={i} className={styles['event']}>
          <time dateTime={event.date} className={styles['when']}>
            {oneYear ? formatShortDate(event.date).replace(/ \d{4}$/, '') : formatShortDate(event.date)}
          </time>
          <span className={styles['rail']} aria-hidden="true" />
          <div className={styles['what']}>
            <p className={styles['event-title']}>
              <WithCites text={event.title} cites={event.cites} {...cite} />
            </p>
            {event.detail !== null && <p className={styles['event-detail']}>{event.detail}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}

// ---------- facts ----------

function CopyValue({
  label,
  value,
  onFailed,
}: {
  label: string;
  value: string;
  onFailed: () => void;
}): React.ReactElement {
  const [copied, setCopied] = React.useState(false);
  React.useEffect(() => {
    if (!copied) return undefined;
    const timer = window.setTimeout(() => setCopied(false), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);
  return (
    <IconButton
      size="small"
      label={copied ? `${label} copied` : `Copy ${label.toLowerCase()}`}
      className={cn(styles['copy'], copied && styles['copied'])}
      onClick={() => {
        void copyText(value).then((ok) => (ok ? setCopied(true) : onFailed()));
      }}
    >
      <Icon name={copied ? 'check' : 'copy'} size="small" />
    </IconButton>
  );
}

function AnswerFacts({ block, ...cite }: CiteProps & { block: FactsBlock }): React.ReactElement {
  const [failed, setFailed] = React.useState(false);
  return (
    <>
      <dl className={styles['facts']}>
        {block.items.map((item, i) => (
          <div key={i} className={styles['fact']}>
            <dt className={styles['fact-label']}>
              <WithCites text={item.label} cites={item.cites} {...cite} />
            </dt>
            <dd className={styles['fact-value']}>
              <span className={styles['fact-text']}>{item.value}</span>
              <CopyValue label={item.label} value={item.value} onFailed={() => setFailed(true)} />
            </dd>
          </div>
        ))}
      </dl>
      <p role="status" className={cn(styles['copy-failed'], !failed && 'visually-hidden')}>
        {failed ? COPY_FAILED : ''}
      </p>
    </>
  );
}

// ---------- svg figure ----------

function AnswerSvg({ block }: { block: SvgBlock }): React.ReactElement {
  // An image never runs script, whatever the text holds.
  const src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(block.svg)}`;
  return (
    <figure className={styles['svg-figure']}>
      <img className={styles['svg-image']} src={src} alt={block.title} />
      {block.caption !== null && <figcaption className={styles['svg-caption']}>{block.caption}</figcaption>}
    </figure>
  );
}

// ---------- the list ----------

export interface AnswerBlocksProps extends CiteProps {
  blocks: readonly Block[];
  /** Brings each block in once, after the prose before it: the ms the first one waits. */
  revealAfter?: number | null;
}

const REVEAL_GAP_MS = 90;

/** When the last of these blocks starts to come in, for blocks that wait `revealAfter` ms; null when none is drawn here. */
export function lastBlockDelay(blocks: readonly Block[], revealAfter: number): number | null {
  const count = blocks.filter((block) => block.type !== 'figure').length;
  return count === 0 ? null : revealAfter + (count - 1) * REVEAL_GAP_MS;
}

/** The blocks that follow the prose, each under its title. A figure leads the answer and is not drawn here. */
export function AnswerBlocks({
  blocks,
  revealAfter = null,
  ...cite
}: AnswerBlocksProps): React.ReactElement | null {
  const ids = React.useId();
  const shown = blocks.filter((block) => block.type !== 'figure');
  if (shown.length === 0) return null;
  return (
    <div className={styles['blocks']}>
      {shown.map((block, i) => {
        const title = 'title' in block ? block.title : null;
        const titleId = `${ids}-${i}`;
        return (
          <section
            key={i}
            className={cn(styles['block'], revealAfter !== null && styles['rise'])}
            style={
              revealAfter !== null
                ? ({ '--delay': `${revealAfter + i * REVEAL_GAP_MS}ms` } as React.CSSProperties)
                : undefined
            }
            aria-labelledby={title !== null ? titleId : undefined}
          >
            {title !== null && block.type !== 'chart' && (
              // Named by the title alone, so the region and table it names are not read with its citations.
              <h3 id={titleId} className={styles['title']} aria-label={title}>
                <WithCites text={title} cites={'cites' in block ? block.cites : []} {...cite} />
              </h3>
            )}
            {block.type === 'table' && <AnswerTable block={block} titleId={titleId} {...cite} />}
            {block.type === 'chart' && <AnswerChart block={block} titleId={titleId} {...cite} />}
            {block.type === 'timeline' && <AnswerTimeline block={block} {...cite} />}
            {block.type === 'facts' && <AnswerFacts block={block} {...cite} />}
            {block.type === 'svg' && <AnswerSvg block={block} />}
          </section>
        );
      })}
    </div>
  );
}
