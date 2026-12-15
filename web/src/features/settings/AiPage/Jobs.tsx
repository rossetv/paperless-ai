import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { cn } from '../../../lib/cn';
import { canAnimate, playExit, prefersReducedMotion, readDurationToken, usePresence } from '../../../lib/motion';
import { NumberField } from '../controls/NumberField';
import { SelectField } from '../controls/SelectField';
import { SettingRow } from '../SettingRow/SettingRow';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { effortOptions } from '../fieldModel/helpers';
import { EMBEDDING_DIMENSIONS_MAX, EMBEDDING_PROVIDER_OPTIONS, PROVIDER_OPTIONS } from '../fieldModel/sections';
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

/** A change to `key` waits to be saved, and saving it re-indexes: only then is it marked. */
function reindexing({ values, saved, reindexKeys }: Pick<PageProps, 'values' | 'saved' | 'reindexKeys'>, key: string): boolean {
  return reindexKeys.has(key) && String(values[key] ?? '') !== String(saved[key] ?? '');
}

interface EditorProps extends PageProps {
  job: Job;
  /** Called after a switch to Ollama while it has no address, so the page can ask for one. */
  onChoseOllama: () => void;
}

/** The provider, models and thinking of one job, edited in place. */
function JobEditor({ job, values, onChange, onChangeMany, rejected, onReject, reindexKeys, unsetKeys, saved, catalogue, catalogueFailed, onChoseOllama }: EditorProps): React.ReactElement {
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
  const editorRef = React.useRef<HTMLDivElement>(null);
  // Where the provider choice sat when it was clicked: a switch can open a key row above it or
  // a mark beside it, and the page is moved back so what was clicked stays under the pointer.
  const anchorTop = React.useRef<number | null>(null);
  const providerChoice = (): Element | null | undefined => editorRef.current?.querySelector('[role="radiogroup"]');

  React.useLayoutEffect(() => {
    const top = anchorTop.current;
    anchorTop.current = null;
    const el = providerChoice();
    if (top === null || el == null) return;
    const moved = el.getBoundingClientRect().top - top;
    if (moved !== 0) window.scrollBy(0, moved);
  }, [provider]);

  const chooseProvider = (next: string): void => {
    if (catalogue === undefined) return;
    anchorTop.current = providerChoice()?.getBoundingClientRect().top ?? null;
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
  const dimensions = typeof values['EMBEDDING_DIMENSIONS'] === 'number' ? values['EMBEDDING_DIMENSIONS'] : 0;
  const knownWidth = index ? embeddingDimensions(catalogue, String(values[def.model] ?? '')) : undefined;
  // A model's own width needs no choosing; a saved width that differs from it stays editable.
  const widthHint =
    knownWidth === undefined
      ? 'The width of the model’s vectors, from its documentation.'
      : dimensions === knownWidth
        ? 'Set by the model.'
        : `The model makes ${knownWidth.toLocaleString()}; this index uses ${dimensions.toLocaleString()}.`;

  return (
    <div ref={editorRef} className={styles['editor']} id={`job-${job}-editor`}>
      <SettingRow label="Provider" hint={providerHint} requiresReindex={reindexing({ values, saved, reindexKeys }, def.provider)}>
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
        requiresReindex={reindexing({ values, saved, reindexKeys }, def.model)}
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
          <span className={styles['thinking']}>
            <SelectField
              id={`setting-${def.third}`}
              label={`${def.label} thinking`}
              options={thinking}
              value={shownEffort(provider, models, String(values[def.third] ?? ''))}
              onChange={(next) => onChange(def.third, next)}
            />
          </span>
        </SettingRow>
      )}
      {index && (
        <SettingRow label="Dimensions" hint={widthHint}>
          {knownWidth !== dimensions || rejected['EMBEDDING_DIMENSIONS'] !== undefined ? (
            <NumberField
              id="setting-EMBEDDING_DIMENSIONS"
              label="Search index dimensions"
              value={dimensions}
              min={1}
              max={EMBEDDING_DIMENSIONS_MAX}
              onChange={(next) => onChange('EMBEDDING_DIMENSIONS', next)}
              rejected={rejected['EMBEDDING_DIMENSIONS']}
              onReject={(text) => onReject('EMBEDDING_DIMENSIONS', text)}
            />
          ) : (
            <span className={styles['fixed']}>{dimensions.toLocaleString()}</span>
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

/** The editor folds shut from the height it has; under reduced motion it goes at once. */
function fold(element: HTMLDivElement, signal: AbortSignal): Promise<void> {
  if (prefersReducedMotion()) return Promise.resolve();
  return playExit(element, [
    { height: `${element.offsetHeight}px`, overflow: 'clip' },
    { height: '0px', opacity: 0, overflow: 'clip' },
  ], signal);
}

/**
 * Grows the editor to the height it needs, in the app's standard ease-out: from nothing, or,
 * reopened while it still folds, from where the fold has got to.
 */
function unfold(element: HTMLDivElement): void {
  if (!canAnimate() || prefersReducedMotion()) return;
  const root = getComputedStyle(document.documentElement);
  const folding = element.getAnimations();
  const from = folding.length > 0 ? { height: `${element.offsetHeight}px`, opacity: getComputedStyle(element).opacity } : { height: '0px', opacity: 0 };
  // A fold holds its last frame, so its height is measured only once it is gone.
  for (const animation of folding) animation.cancel();
  element.animate([
      { ...from, overflow: 'clip' },
      { height: `${element.offsetHeight}px`, opacity: 1, overflow: 'clip' },
    ], {
    duration: readDurationToken('--duration-standard', 240),
    easing: root.getPropertyValue('--easing-out').trim() || 'ease-out',
  });
}

function JobRow(props: JobRowProps): React.ReactElement {
  const { job, open, onToggle, values, saved, catalogue, reindexKeys } = props;
  const def = jobDef(job);
  const reindexPending = [def.provider, def.model, def.third].some((key) => reindexing({ values, saved, reindexKeys }, key));
  const { present, leaving, ref } = usePresence<HTMLDivElement>(open, fold);
  // Opened on arrival (a link to the job) it is simply there; opened by hand it grows.
  const opened = React.useRef(open);
  React.useLayoutEffect(() => {
    if (open && !opened.current && ref.current !== null) unfold(ref.current);
    opened.current = open;
  }, [open, ref]);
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
        {reindexPending && <span className={styles['job-note']}>Re-indexes on save</span>}
        <Icon name="chevron-down" size="small" className={styles['job-chevron']} />
      </button>
      {present && (
        <div ref={ref} className={styles['fold']} inert={leaving}>
          <JobEditor {...props} />
        </div>
      )}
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
