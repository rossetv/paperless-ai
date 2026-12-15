import type React from 'react';

/* The shapes of the search pipeline's stages, as the trace panel draws them. */

/** Lifecycle state of one pipeline stage. */
export type PipelineStageState = 'done' | 'active' | 'pending';

/**
 * A single document's keep/drop verdict from the relevance judge, rendered as
 * a sublist under the judge stage. `title` falls back to the doc id when null;
 * `reason` is model-generated text shown as escaped text (never HTML).
 *
 * `score` is the judge's 0–1 relevance score (null when the wire omitted it);
 * `paperlessUrl` is the document's deep link, present so the row can offer a
 * preview control. Both come from the judge phase's per-document detail.
 */
export interface StageVerdict {
  docId: number;
  title: string | null;
  keep: boolean;
  reason: string;
  score: number | null;
  paperlessUrl: string | null;
}

/** One stage of the agentic-search pipeline. */
export interface PipelineStage {
  /** Short stage name, e.g. "Planning the query". */
  label: string;
  /** One-line description, used when no richer `detailNode` is supplied. */
  detail: string;
  /** Lifecycle state — drives the dot styling and the "in progress" pill. */
  state: PipelineStageState;
  /**
   * A rich detail node rendered in place of `detail` when present (e.g. the
   * planner's rewritten query as an emphasised run). Falls back to `detail`.
   */
  detailNode?: React.ReactNode;
  /**
   * A one-line phase summary shown on the stage row (e.g. "3 searches planned").
   * In collapsible mode this is the always-visible `<summary>` line; in the
   * lean live rail it is the only thing shown. Falls back to `detailNode`/`detail`.
   */
  summary?: React.ReactNode;
  /**
   * The expandable rich detail for the phase, shown only in collapsible mode
   * inside the disclosure body (e.g. the per-spec search list, the resolved
   * filters, the retrieved chunks). Absent for phases with nothing to expand.
   */
  body?: React.ReactNode;
  /**
   * A compact "tokens · cost" label (e.g. "1.2k tok · $0.004"), shown as a chip
   * on the stage row. Absent for non-LLM stages.
   */
  costLabel?: string;
  /** Friendly model name, shown muted beside the label on the row. Absent when unknown. */
  model?: string;
  /**
   * The judge's per-document verdicts, rendered as a kept/dropped sublist under
   * the stage. Only the judge stage supplies these.
   */
  verdicts?: StageVerdict[];
}
