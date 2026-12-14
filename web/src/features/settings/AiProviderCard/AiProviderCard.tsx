/**
 * The "AI provider" card at the top of Connections: one switch that moves every AI step to a
 * provider, a summary of where each step runs, and, while a provider change is unsaved, a
 * table of each step's model now and after saving.
 */

import React from 'react';
import type { LlmProvider, ProviderCatalogue } from '../../../api/types';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { applyGlobalProvider, describeSetup } from '../providerSwitch';
import { CATALOGUE_FAILED_HINT } from '../SettingsSection/SettingsSection';
import type { SetupDescription, Step } from '../providerSwitch';
import styles from './AiProviderCard.module.css';

type Values = Readonly<Record<string, string>>;

export interface AiProviderCardProps {
  /** The unsaved form values, as strings; a list is comma-joined. */
  values: Values;
  /** The saved values in the same shape; until they load, no review table is shown. */
  saved: Values | undefined;
  /** Until the catalogue loads, the switch is disabled: it holds every provider's defaults. */
  catalogue: ProviderCatalogue | undefined;
  /** The catalogue failed to load, so the locked switch says why. */
  catalogueFailed?: boolean | undefined;
  /** Ollama can only be chosen once its URL is set. */
  ollamaAvailable: boolean;
  onChangeMany: (changes: Record<string, string>) => void;
  /** Opens the Anthropic key field; offered when a step is on Anthropic without a key. */
  onAddAnthropicKey: () => void;
}

const PROVIDER_LABELS: Record<LlmProvider, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  ollama: 'Ollama',
};

interface StepRow {
  step: Step;
  label: string;
  providerKey: string;
  modelKey: string;
}

const STEP_ROWS: readonly StepRow[] = [
  { step: 'ocr', label: 'OCR', providerKey: 'OCR_PROVIDER', modelKey: 'OCR_MODELS' },
  { step: 'classify', label: 'Classification', providerKey: 'CLASSIFY_PROVIDER', modelKey: 'CLASSIFY_MODELS' },
  { step: 'planner', label: 'Search planner', providerKey: 'SEARCH_PLANNER_PROVIDER', modelKey: 'SEARCH_PLANNER_MODEL' },
  { step: 'judge', label: 'Relevance judge', providerKey: 'SEARCH_JUDGE_PROVIDER', modelKey: 'SEARCH_JUDGE_MODEL' },
  { step: 'answer', label: 'Search answer', providerKey: 'SEARCH_ANSWER_PROVIDER', modelKey: 'SEARCH_ANSWER_MODEL' },
];

const IDLE_HINT =
  'Runs OCR, classification and search on one provider, with its recommended models. ' +
  'Fine-tune any step in its own section. Embeddings for search always use OpenAI or Ollama: ' +
  'Anthropic has no embeddings.';

const PREVIEW_HINT = 'Nothing changes until you save. Review the changes below.';

function modelIds(raw: string | undefined): string[] {
  return (raw ?? '')
    .split(',')
    .map((id) => id.trim())
    .filter((id) => id.length > 0);
}

function findModel(catalogue: ProviderCatalogue | undefined, provider: LlmProvider, id: string) {
  if (catalogue === undefined) return undefined;
  return (
    catalogue.providers[provider].models.find((m) => m.id === id) ??
    Object.values(catalogue.providers)
      .flatMap((entry) => entry.models)
      .find((m) => m.id === id)
  );
}

function modelChain(
  catalogue: ProviderCatalogue | undefined,
  provider: LlmProvider,
  raw: string | undefined,
): string {
  const ids = modelIds(raw);
  if (ids.length === 0) return '—';
  return ids.map((id) => findModel(catalogue, provider, id)?.label ?? id).join(' → ');
}

function formatDollars(amount: number): string {
  if (Number.isInteger(amount)) return `$${amount}`;
  return `$${amount.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
}

/** The input / output price of the first model tried, per million tokens. */
function priceOf(
  catalogue: ProviderCatalogue | undefined,
  provider: LlmProvider,
  raw: string | undefined,
): string {
  if (provider === 'ollama') return 'Local, no charge';
  const first = modelIds(raw)[0];
  const model = first === undefined ? undefined : findModel(catalogue, provider, first);
  if (model?.input_per_mtok == null || model.output_per_mtok == null) return 'unknown';
  return `${formatDollars(model.input_per_mtok)} / ${formatDollars(model.output_per_mtok)}`;
}

function providerAt(setup: SetupDescription, step: Step): LlmProvider {
  return setup.kind === 'single' ? setup.provider : setup.byStep[step];
}

function sameModels(a: string | undefined, b: string | undefined): boolean {
  return modelIds(a).join(',') === modelIds(b).join(',');
}

export function AiProviderCard({
  values,
  saved,
  catalogue,
  catalogueFailed = false,
  ollamaAvailable,
  onChangeMany,
  onAddAnthropicKey,
}: AiProviderCardProps): React.ReactElement {
  const now = describeSetup(values);
  const before = saved === undefined ? undefined : describeSetup(saved);
  const pending =
    saved !== undefined &&
    before !== undefined &&
    STEP_ROWS.some(
      (row) =>
        providerAt(now, row.step) !== providerAt(before, row.step) ||
        !sameModels(values[row.modelKey], saved[row.modelKey]),
    );

  const anthropicKeyMissing = (values['ANTHROPIC_API_KEY'] ?? '').trim() === '';
  const onAnthropic = STEP_ROWS.some((row) => providerAt(now, row.step) === 'anthropic');

  const titleId = React.useId();

  const handleSwitch = (next: string): void => {
    if (catalogue === undefined) return;
    if (next !== 'openai' && next !== 'anthropic' && next !== 'ollama') return;
    onChangeMany(applyGlobalProvider(values, next, catalogue));
  };

  const embeddingsLabel = PROVIDER_LABELS[now.embeddings];

  return (
    <section className={styles['card']} aria-labelledby={titleId}>
      <div className={styles['head']}>
        <div className={styles['intro']}>
          <h3 id={titleId} className={styles['title']}>
            AI provider
          </h3>
          <p className={styles['hint']}>{pending ? PREVIEW_HINT : IDLE_HINT}</p>
          {catalogue === undefined && catalogueFailed && (
            <p className={styles['hint']}>{CATALOGUE_FAILED_HINT}</p>
          )}
        </div>
        <div className={styles['switch']}>
          {now.kind === 'mixed' && (
            <span className={styles['mixed']} aria-hidden="true">
              Mixed
            </span>
          )}
          <Segmented
            label={now.kind === 'mixed' ? 'AI provider, mixed: steps run on different providers' : 'AI provider'}
            value={now.kind === 'single' ? now.provider : ''}
            onChange={handleSwitch}
            disabled={catalogue === undefined}
            options={[
              { value: 'openai', label: 'OpenAI' },
              { value: 'anthropic', label: 'Anthropic' },
              {
                value: 'ollama',
                label: 'Ollama',
                disabled: !ollamaAvailable,
                ...(ollamaAvailable ? {} : { title: 'Configure Ollama under Connections to enable' }),
              },
            ]}
          />
        </div>
      </div>

      <div role="status" className={styles['notice-slot']}>
        {onAnthropic && anthropicKeyMissing && (
          <div className={styles['notice']}>
            <span className={styles['notice-dot']} aria-hidden="true" />
            <p className={styles['notice-text']}>
              Add an Anthropic API key before saving: steps set to Anthropic cannot run without it.
            </p>
            <button type="button" className={styles['notice-button']} onClick={onAddAnthropicKey}>
              Add Anthropic key
            </button>
          </div>
        )}
      </div>

      {pending && saved !== undefined && before !== undefined ? (
        <div className={styles['preview']}>
          <table className={styles['table']}>
            <caption className="visually-hidden">Changes to each step after saving</caption>
            <thead>
              <tr>
                <th scope="col">Step</th>
                <th scope="col">Now</th>
                <th scope="col">After saving</th>
                <th scope="col">Price per 1M tokens (in / out)</th>
              </tr>
            </thead>
            <tbody>
              {STEP_ROWS.map((row) => {
                const after = providerAt(now, row.step);
                return (
                  <tr key={row.step}>
                    <th scope="row">{row.label}</th>
                    <td data-label="Now" className={styles['muted']}>
                      {modelChain(catalogue, providerAt(before, row.step), saved[row.modelKey])}
                    </td>
                    <td data-label="After saving" className={styles['strong']}>
                      {modelChain(catalogue, after, values[row.modelKey])}
                    </td>
                    <td data-label="Price per 1M (in / out)">
                      {priceOf(catalogue, after, values[row.modelKey])}
                    </td>
                  </tr>
                );
              })}
              <tr>
                <th scope="row">Embeddings</th>
                <td data-label="Now" className={styles['muted']}>
                  {embeddingsLabel} {values['EMBEDDING_MODEL'] ?? ''}
                </td>
                <td data-label="After saving" className={styles['muted']}>
                  Stays on {embeddingsLabel} (no re-embed)
                </td>
                <td data-label="Price per 1M (in / out)" className={styles['muted']}>
                  unchanged
                </td>
              </tr>
            </tbody>
          </table>
          <p className={styles['footnote']}>
            &ldquo;A → B&rdquo; means try A first, then B. Reasoning effort resets to the provider&rsquo;s
            default. Fine-tune any step in its own section afterwards.
          </p>
        </div>
      ) : (
        <dl className={styles['summary']}>
          {STEP_ROWS.map((row) => (
            <div key={row.step} className={styles['summary-item']}>
              <dt>{row.label}</dt>
              <dd>{PROVIDER_LABELS[providerAt(now, row.step)]}</dd>
            </div>
          ))}
          <div className={styles['summary-item']}>
            <dt>Embeddings</dt>
            <dd>{embeddingsLabel}</dd>
          </div>
        </dl>
      )}
    </section>
  );
}
