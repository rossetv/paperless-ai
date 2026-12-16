/**
 * The one switch that moves every job but the search index to a provider at its recommended
 * models and thinking, and, while that is unsaved, a table of each job's model now and after.
 */

import React from 'react';
import type { LlmProvider, ProviderCatalogue } from '../../../api/types';
import { Disclosure } from '../../../components/primitives/Disclosure/Disclosure';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { modelIds, modelLabel, toStrings } from '../aiSummary';
import { JOBS, PROVIDER_NAMES, STEPS, applyGlobalProvider, describeSetup, jobDef } from '../providerSwitch';
import type { SetupDescription, Step } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { dollars } from './ModelPicker';
import { CATALOGUE_FAILED, CATALOGUE_LOADING } from './Jobs';
import { PROVIDERS } from './Keys';
import { ProviderChoice } from './ProviderChoice';
import styles from './AiPage.module.css';

const ALL_JOBS = 'Reads scans, sorts documents and writes answers. Each job’s model is below.';
const MIXED = 'Mixed: each job is set below.';

/** A key or address is there; a cleared secret reads as empty. */
function hasValue(values: Record<string, string>, key: string): boolean {
  const value = values[key];
  return value !== undefined && value !== 'null' && value.trim() !== '';
}

function chain(catalogue: ProviderCatalogue | undefined, raw: string | undefined): string {
  const ids = modelIds(raw);
  return ids.length === 0 ? '—' : ids.map((id) => modelLabel(catalogue, id)).join(' → ');
}

/** The input / output price of the first model tried, per million tokens. */
export function priceOf(catalogue: ProviderCatalogue | undefined, provider: LlmProvider, id: string | undefined): string {
  if (provider === 'ollama') return 'Local, no charge';
  const model = id === undefined ? undefined : catalogue?.providers[provider].models.find((m) => m.id === id);
  if (model?.input_per_mtok == null || model.output_per_mtok == null) return 'Not known';
  return `${dollars(model.input_per_mtok)} / ${dollars(model.output_per_mtok)}`;
}

function providerAt(setup: SetupDescription, step: Step): LlmProvider {
  return setup.kind === 'single' ? setup.provider : setup.byStep[step];
}

export function ProviderSwitch({
  values,
  saved,
  catalogue,
  catalogueFailed,
  onChangeMany,
  onChoseOllama,
}: PageProps & { onChoseOllama: () => void }): React.ReactElement {
  const now = toStrings(values);
  const before = toStrings(saved);
  const setupNow = describeSetup(now);
  const setupBefore = describeSetup(before);
  const pending = STEPS.some(
    (step) =>
      providerAt(setupNow, step) !== providerAt(setupBefore, step) ||
      modelIds(now[jobDef(step).model]).join(',') !== modelIds(before[jobDef(step).model]).join(','),
  );

  const choose = (next: LlmProvider): void => {
    if (catalogue === undefined) return;
    const changes = applyGlobalProvider(now, next, catalogue);
    // LLM_PROVIDER only follows the jobs: back where they were saved, it goes back too, so the switch leaves nothing to save.
    const after = { ...now, ...changes };
    const jobsAsSaved = STEPS.every((step) => {
      const def = jobDef(step);
      return [def.provider, def.model, def.third].every((key) => after[key] === before[key]);
    });
    if (jobsAsSaved && before['LLM_PROVIDER'] !== undefined) changes['LLM_PROVIDER'] = before['LLM_PROVIDER'];
    onChangeMany(changes);
    if (next === 'ollama' && (now['OLLAMA_BASE_URL'] ?? '').trim() === '') onChoseOllama();
  };

  const locked = catalogue === undefined;
  const index = PROVIDER_NAMES[setupNow.embeddings];
  return (
    <SettingsGroup title="Provider">
      <div className={styles['switch']}>
        <ProviderChoice
          label={setupNow.kind === 'mixed' ? 'Provider for every job, mixed: the jobs run on different providers' : 'Provider for every job'}
          value={setupNow.kind === 'single' ? setupNow.provider : ''}
          providers={PROVIDERS}
          details={{
            openai: hasValue(now, 'OPENAI_API_KEY') ? 'Cloud, key added' : 'Cloud, no key yet',
            anthropic: hasValue(now, 'ANTHROPIC_API_KEY') ? 'Cloud, key added' : 'Cloud, no key yet',
            ollama: hasValue(now, 'OLLAMA_BASE_URL') ? 'Runs on your machine' : 'Your machine, no address yet',
          }}
          onChange={choose}
          disabled={locked}
        />
        <p className={styles['switch-line']}>
          {locked ? (catalogueFailed ? CATALOGUE_FAILED : CATALOGUE_LOADING) : setupNow.kind === 'mixed' ? MIXED : ALL_JOBS}
        </p>
      </div>
      {pending && (
        <Disclosure summary="What changes for each job" className={styles['review'] ?? ''}>
          <div className={styles['preview']}>
            <table className={styles['table']}>
              <caption className="visually-hidden">What each job runs on after saving</caption>
              <thead>
                <tr>
                  <th scope="col">Job</th>
                  <th scope="col">Now</th>
                  <th scope="col">After saving</th>
                  <th scope="col">Price per 1M tokens, in / out</th>
                </tr>
              </thead>
              <tbody>
                {JOBS.filter((def) => def.job !== 'index').map((def) => {
                  const after = providerAt(setupNow, def.job as Step);
                  return (
                    <tr key={def.job}>
                      <th scope="row">{def.label}</th>
                      <td data-label="Now" className={styles['muted']}>
                        {chain(catalogue, before[def.model])}
                      </td>
                      <td data-label="After saving" className={styles['strong']}>
                        {chain(catalogue, now[def.model])}
                      </td>
                      <td data-label="Price" className={styles['price']}>
                        {priceOf(catalogue, after, modelIds(now[def.model])[0])}
                      </td>
                    </tr>
                  );
                })}
                <tr>
                  <th scope="row">Search index</th>
                  <td data-label="Now" className={styles['muted']}>
                    {index} · {modelLabel(catalogue, now['EMBEDDING_MODEL'] ?? '')}
                  </td>
                  <td data-label="After saving" className={styles['muted']}>
                    Stays on {index}, nothing rebuilt
                  </td>
                  <td data-label="Price" className={styles['muted']}>
                    Unchanged
                  </td>
                </tr>
              </tbody>
            </table>
            <p className={styles['footnote']}>“A → B” means try A first, then B. Thinking goes back to what each provider recommends.</p>
          </div>
        </Disclosure>
      )}
    </SettingsGroup>
  );
}
