import React from 'react';
import type { SourceDocument } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { answerUnits, readAnswer, type TextBlock, type Unit } from '../ask';
import styles from './AnswerText.module.css';

// The whole answer is in view within this, however long it is.
const REVEAL_BUDGET_MS = 1400;
const REVEAL_STEP_MS = 26;

/** The gap in ms between one word coming in and the next, for an answer of this many words. */
export function revealStep(words: number): number {
  return words <= 0 ? 0 : Math.min(REVEAL_STEP_MS, REVEAL_BUDGET_MS / words);
}

export interface AnswerTextProps {
  answer: string;
  /** In citation order: a `[id]` marker becomes the number of that source here. */
  sources: readonly SourceDocument[];
  /** Drops markers instead of showing them, for an answer whose sources are not shown. */
  dropCitations?: boolean;
  /** Brings the words in one after another, for an answer that has just arrived. */
  reveal?: boolean;
  /** Opens the cited source. */
  onCite?: (n: number) => void;
  /** The source a pointer or focus is on, or null when it leaves. */
  onPointCite?: (n: number | null) => void;
}

/**
 * The answer as prose: paragraphs, headings, lists and tables of words, bold
 * runs and numbered citations. A citation stays on the line of the word
 * before it. Every word is a text node; nothing in the answer becomes markup.
 */
export function AnswerText({
  answer,
  sources,
  dropCitations = false,
  reveal = false,
  onCite,
  onPointCite,
}: AnswerTextProps): React.ReactElement {
  const blocks = React.useMemo(() => readAnswer(answer, sources, dropCitations), [answer, sources, dropCitations]);
  const total = answerUnits(blocks).length;
  const step = revealStep(total);
  let index = 0;

  const order = (): React.CSSProperties | undefined =>
    reveal ? ({ '--i': index++ } as React.CSSProperties) : undefined;

  function renderUnit(unit: Unit, key: number): React.ReactNode {
    const style = order();
    const word =
      unit.word === null ? null : unit.word.bold ? <strong>{unit.word.text}</strong> : unit.word.text;
    const cites = unit.cites.map((cite, i) => {
      const source = sources[cite.n - 1];
      return (
        <button
          key={i}
          type="button"
          className={styles['cite']}
          aria-label={`Source ${cite.n}${source?.title != null ? `: ${source.title}` : ''}`}
          onClick={() => onCite?.(cite.n)}
          onPointerEnter={() => onPointCite?.(cite.n)}
          onPointerLeave={() => onPointCite?.(null)}
          onFocus={() => onPointCite?.(cite.n)}
          onBlur={() => onPointCite?.(null)}
        >
          {cite.n}
        </button>
      );
    });
    return (
      <React.Fragment key={key}>
        {unit.spaced && ' '}
        <span className={cites.length > 0 ? styles['held'] : styles['word']} style={style}>
          {word}
          {cites}
        </span>
      </React.Fragment>
    );
  }

  // Called in reading order, so each word's place in the reveal follows the text.
  function renderBlock(block: TextBlock, key: number): React.ReactNode {
    switch (block.kind) {
      case 'paragraph':
        return (
          <p key={key}>
            {block.lines.map((units, l) => (
              <React.Fragment key={l}>
                {l > 0 && <br />}
                {units.map(renderUnit)}
              </React.Fragment>
            ))}
          </p>
        );
      case 'heading':
        return (
          <h3 key={key} className={styles['heading']}>
            {block.units.map(renderUnit)}
          </h3>
        );
      case 'list': {
        const items = block.items.map((units, i) => <li key={i}>{units.map(renderUnit)}</li>);
        return block.ordered ? (
          <ol key={key} className={styles['list']} start={block.start}>
            {items}
          </ol>
        ) : (
          <ul key={key} className={styles['list']}>
            {items}
          </ul>
        );
      }
      case 'table':
        return (
          <div key={key} className={styles['table-box']}>
            <table className={styles['table']}>
              <thead>
                <tr>
                  {block.head.map((units, c) => (
                    <th key={c} scope="col">
                      {units.map(renderUnit)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {block.rows.map((row, r) => (
                  <tr key={r}>
                    {row.map((units, c) => (
                      <td key={c}>{units.map(renderUnit)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
    }
  }

  return (
    <div
      className={cn(styles['answer'], reveal && styles['reveal'])}
      style={reveal ? ({ '--step': `${step}ms` } as React.CSSProperties) : undefined}
    >
      {blocks.map(renderBlock)}
    </div>
  );
}
