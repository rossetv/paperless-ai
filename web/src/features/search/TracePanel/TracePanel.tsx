import React from 'react';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import type { CostSummary, PhaseRecord } from '../../../api/types';
import type { PipelineStage, StageVerdict } from '../../../components/primitives/PipelineStages/PipelineStages';
import { formatSummaryCostLabel, phaseToStages } from '../trace/phaseStages';
import styles from './TracePanel.module.css';

export interface TracePanelProps {
  /** In order; after a failure, the phases that ran before it. */
  phases: PhaseRecord[];
  /** Omitted after a failure, where no honest total exists. */
  cost?: CostSummary;
  /** Opens a document the relevance check looked at. */
  onOpenDocument?: (documentId: number) => void;
}

function Verdicts({
  verdicts,
  onOpenDocument,
}: {
  verdicts: StageVerdict[];
  onOpenDocument: ((documentId: number) => void) | undefined;
}): React.ReactElement {
  return (
    <ul className={styles['verdicts']}>
      {verdicts.map((verdict) => {
        const title = verdict.title ?? `Document ${verdict.docId}`;
        return (
          <li key={verdict.docId} className={styles['verdict']}>
            <span className={styles['verdict-text']}>
              <span className={styles['verdict-title']}>
                {verdict.score !== null && <span className={styles['score']}>{verdict.score.toFixed(2)}</span>}
                {onOpenDocument !== undefined ? (
                  <button type="button" className={styles['open']} onClick={() => onOpenDocument(verdict.docId)}>
                    {title}
                  </button>
                ) : (
                  title
                )}
              </span>
              {verdict.reason !== '' && <span className={styles['reason']}>{verdict.reason}</span>}
            </span>
            <span className={verdict.keep ? styles['kept'] : styles['dropped']}>{verdict.keep ? 'Kept' : 'Dropped'}</span>
          </li>
        );
      })}
    </ul>
  );
}

function StageHead({ stage }: { stage: PipelineStage }): React.ReactElement {
  return (
    <span className={styles['head']}>
      <span className={styles['label']}>{stage.label}</span>
      {stage.model !== undefined && <span className={styles['model']}>{stage.model}</span>}
      {stage.costLabel !== undefined && <span className={styles['cost']}>{stage.costLabel}</span>}
      <span className={styles['summary']}>{stage.summary ?? stage.detailNode ?? stage.detail}</span>
    </span>
  );
}

/**
 * "How this was found": every step the search took, each with what it did,
 * its model and its cost, folded away until asked for. Nothing for a search
 * that stopped before any step ran.
 */
export function TracePanel({ phases, cost, onOpenDocument }: TracePanelProps): React.ReactElement | null {
  if (phases.length === 0) return null;
  const stages = phaseToStages(phases, null);
  const total = cost !== undefined ? formatSummaryCostLabel(cost) : undefined;

  return (
    <Disclosure
      className={styles['panel'] ?? ''}
      summary={
        <span className={styles['title']}>
          How this was found
          {total !== undefined && <span className={styles['total']}>{total}</span>}
        </span>
      }
    >
      <ol className={styles['stages']}>
        {stages.map((stage, i) => {
          const verdicts = stage.verdicts !== undefined && stage.verdicts.length > 0 ? stage.verdicts : undefined;
          const expandable = stage.body !== undefined || verdicts !== undefined;
          return (
            <li key={i} className={styles['stage']}>
              {expandable ? (
                <details className={styles['details']}>
                  <summary className={styles['row']}>
                    <StageHead stage={stage} />
                  </summary>
                  <div className={styles['body']}>
                    {stage.body}
                    {verdicts !== undefined && <Verdicts verdicts={verdicts} onOpenDocument={onOpenDocument} />}
                  </div>
                </details>
              ) : (
                <div className={styles['row']}>
                  <StageHead stage={stage} />
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </Disclosure>
  );
}
