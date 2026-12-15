import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { cn } from '../../../lib/cn';
import { NumberField } from '../controls/NumberField';
import { SettingRow } from '../SettingRow/SettingRow';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { effortOptions } from '../fieldModel/helpers';
import { EMBEDDING_PROVIDER_OPTIONS, PROVIDER_OPTIONS } from '../fieldModel/sections';
import { jobSummary, modelIds, shownEffort, toStrings } from '../aiSummary';
import {
  applyIndexProvider,
  applyStepProvider,
  embeddingDimensions,
  jobDef,
  providersByJob,
} from '../providerSwitch';
import type { Job, Step } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { ModelPicker, modelOptions } from './ModelPicker';
import styles from './AiPage.module.css';

const QUESTION_JOBS: readonly Step[] = ['planner', 'judge', 'answer'];

const PLACEHOLDER: Record<LlmProvider, string> = {
  openai: 'gpt-…',
  anthropic: 'claude-…',
  ollama: 'gemma3:12b',
};

export const CATALOGUE_LOADING = 'Loading the list of models…';
export const CATALOGUE_FAILED = 'The list of models failed to load, so the provider cannot be changed. Reload to try again.';

interface EditorProps extends PageProps {
  job: Job;
  /** Called after a switch to Ollama while it has no address, so the page can ask for one. */
  onChoseOllama: () => void;
}

/** The provider, models and thinking of one job, edited in place. */
function JobEditor({ job, values, onChange, onChangeMany, reindexKeys, unsetKeys, saved, catalogue, catalogueFailed, onChoseOllama }: EditorProps): React.ReactElement {
  const def = jobDef(job);
  const provider = providersByJob(toStrings(values))[job];
  const models = modelIds(values[def.model]);
  const index = job === 'index';
  const step = index ? undefined : (job as Step);
  const defaults = step === undefined ? undefined : catalogue?.providers[provider].defaults[step];
  const recommended =
    index
      ? (catalogue?.providers[provider].embedding_default ?? undefined)
      : defaults === undefined
        ? undefined
        : 'models' in defaults
          ? defaults.models[0]
          : defaults.model;
  const options = modelOptions(catalogue, provider, recommended, index);
  const [addingBackup, setAddingBackup] = React.useState(false);

  const chooseProvider = (next: string): void => {
    if (catalogue === undefined) return;
    if (index) {
      if (next !== 'openai' && next !== 'ollama') return;
      onChangeMany(applyIndexProvider(toStrings(values), next, catalogue));
    } else {
      if (next !== 'openai' && next !== 'anthropic' && next !== 'ollama') return;
      onChangeMany(applyStepProvider(toStrings(values), job as Step, next, catalogue));
    }
    if (next === 'ollama' && String(values['OLLAMA_BASE_URL'] ?? '').trim() === '') onChoseOllama();
  };

  const setModels = (next: string[]): void => onChange(def.model, next.filter((id) => id.trim() !== ''));

  const chooseIndexModel = (next: string): void => {
    const dimensions = embeddingDimensions(catalogue, next);
    onChangeMany({ EMBEDDING_MODEL: next, ...(dimensions === undefined ? {} : { EMBEDDING_DIMENSIONS: String(dimensions) }) });
  };

  // The judge follows the question job's provider until one is chosen for it.
  const follows =
    job === 'judge' && unsetKeys.has(def.provider) && values[def.provider] === saved[def.provider]
      ? 'Follows Understanding questions until you choose one here.'
      : undefined;
  const locked = catalogue === undefined;
  const providerHint = locked ? (catalogueFailed ? CATALOGUE_FAILED : CATALOGUE_LOADING) : follows;
  const thinking = effortOptions(provider, models);
  const dimensions = values['EMBEDDING_DIMENSIONS'];
  const knownWidth = index ? embeddingDimensions(catalogue, String(values[def.model] ?? '')) : undefined;

  return (
    <div className={styles['editor']} id={`job-${job}-editor`}>
      <SettingRow label="Provider" hint={providerHint} requiresReindex={reindexKeys.has(def.provider)}>
        <Segmented
          label={`${def.label} provider`}
          options={(index ? EMBEDDING_PROVIDER_OPTIONS : PROVIDER_OPTIONS).map((option) => ({
            ...option,
            disabled: locked,
          }))}
          value={provider}
          onChange={chooseProvider}
          className={styles['segments'] ?? ''}
        />
      </SettingRow>
      <SettingRow
        label="Model"
        controlId={`setting-${def.model}`}
        requiresReindex={reindexKeys.has(def.model)}
        hint={index ? 'Changing the provider or model clears the search index and reads every document again.' : undefined}
      >
        <ModelPicker
          id={`setting-${def.model}`}
          label={`${def.label} model`}
          value={def.list ? (models[0] ?? '') : String(values[def.model] ?? '')}
          options={options}
          placeholder={index ? 'nomic-embed-text' : PLACEHOLDER[provider]}
          onChange={(next) => {
            if (index) chooseIndexModel(next);
            else if (def.list) setModels([next, ...models.slice(1)]);
            else onChange(def.model, next);
          }}
        />
      </SettingRow>
      {def.list && (
        <SettingRow label="If it fails, try" hint="Tried in this order when the model before fails or refuses.">
          <div className={styles['backups']}>
            {models.slice(1).map((model, i) => (
              <div key={`${i}-${model}`} className={styles['backup']}>
                <ModelPicker
                  id={`setting-${def.model}-${i + 1}`}
                  label={`${def.label} backup ${i + 1}`}
                  value={model}
                  options={options}
                  placeholder={PLACEHOLDER[provider]}
                  onChange={(next) => setModels(models.map((m, at) => (at === i + 1 ? next : m)))}
                />
                <button
                  type="button"
                  className={styles['remove']}
                  aria-label={`Remove ${model}`}
                  onClick={() => setModels(models.filter((_, at) => at !== i + 1))}
                >
                  <Icon name="close" size="small" />
                </button>
              </div>
            ))}
            {addingBackup && (
              <ModelPicker
                id={`setting-${def.model}-new`}
                label={`${def.label} new backup`}
                value=""
                options={options}
                placeholder={PLACEHOLDER[provider]}
                onChange={(next) => {
                  setAddingBackup(false);
                  setModels([...models, next]);
                }}
              />
            )}
            {!addingBackup && (
              <button type="button" className={styles['add']} onClick={() => setAddingBackup(true)}>
                <Icon name="plus" size="small" />
                Add a backup
              </button>
            )}
          </div>
        </SettingRow>
      )}
      {!index && thinking.length > 0 && (
        <SettingRow label="Thinking" hint="More thinking gives better results, slower and at a higher cost.">
          <Segmented
            label={`${def.label} thinking`}
            options={thinking}
            value={shownEffort(provider, models, String(values[def.third] ?? ''))}
            onChange={(next) => onChange(def.third, next)}
            className={styles['segments'] ?? ''}
          />
        </SettingRow>
      )}
      {index && (
        <SettingRow
          label="Dimensions"
          hint={knownWidth === undefined ? 'The width of the model’s vectors, from its documentation.' : 'Set by the model.'}
        >
          {knownWidth === undefined ? (
            <NumberField
              label="Search index dimensions"
              value={typeof dimensions === 'number' ? dimensions : 0}
              min={1}
              onChange={(next) => onChange('EMBEDDING_DIMENSIONS', next)}
            />
          ) : (
            <span className={styles['fixed']}>{knownWidth.toLocaleString()}</span>
          )}
        </SettingRow>
      )}
    </div>
  );
}

interface JobRowProps extends EditorProps {
  open: boolean;
  onToggle: () => void;
}

function JobRow(props: JobRowProps): React.ReactElement {
  const { job, open, onToggle, values, catalogue, reindexKeys } = props;
  const def = jobDef(job);
  return (
    <div
      className={cn(styles['job'], open && styles['job-open'])}
      id={`job-${job}`}
      data-keys={`${def.provider} ${def.model} ${def.third}`}
    >
      <button
        type="button"
        className={styles['job-head']}
        aria-expanded={open}
        aria-controls={open ? `job-${job}-editor` : undefined}
        onClick={onToggle}
      >
        <span className={styles['job-text']}>
          <span className={styles['job-name']}>{def.label}</span>
          <span className={styles['job-summary']}>{jobSummary(values, job, catalogue)}</span>
        </span>
        {job === 'index' && reindexKeys.has(def.model) && <span className={styles['job-note']}>Re-indexes on save</span>}
        <Icon name="chevron-down" size="small" className={styles['job-chevron']} />
      </button>
      {open && <JobEditor {...props} />}
    </div>
  );
}

export interface JobsProps extends PageProps {
  openJobs: ReadonlySet<Job>;
  onToggle: (job: Job) => void;
  onChoseOllama: () => void;
}

/** What each job runs on: a summary per job, each opening its editor in place. */
export function Jobs({ openJobs, onToggle, ...props }: JobsProps): React.ReactElement {
  const row = (job: Job): React.ReactElement => (
    <JobRow key={job} job={job} open={openJobs.has(job)} onToggle={() => onToggle(job)} {...props} />
  );
  return (
    <>
      <SettingsGroup title="What each job uses" subtitle="Choose a job to change its provider, model and thinking.">
        {row('ocr')}
        {row('classify')}
        <p className={styles['caption']}>Answering a question</p>
        {QUESTION_JOBS.map(row)}
      </SettingsGroup>
      <SettingsGroup label="Search index">{row('index')}</SettingsGroup>
    </>
  );
}
