import React from 'react';
import type { LlmProvider } from '../../../api/types';
import { Icon } from '../../../components/primitives/Icon/Icon';
import { cn } from '../../../lib/cn';
import { canAnimate, playExit, prefersReducedMotion, readDurationToken, usePresence } from '../../../lib/motion';
import { NumberField } from '../controls/NumberField';
import { SelectField } from '../controls/SelectField';
import { SettingRow } from '../SettingRow/SettingRow';
import { SettingsGroup } from '../SettingsGroup/SettingsGroup';
import { effortOptions } from '../fieldModel/helpers';
import { EMBEDDING_DIMENSIONS_MAX } from '../fieldModel/sections';
import { jobSummary, modelIds, shownEffort, toStrings } from '../aiSummary';
import {
  applyIndexProvider,
  applyStepProvider,
  defaultModel,
  embeddingDimensions,
  jobDef,
  providersByJob,
} from '../providerSwitch';
import type { Job, Step } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { ModelOrder } from './ModelOrder';
import { ModelPicker, modelOptions } from './ModelPicker';
import { PROVIDERS } from './Keys';
import { ProviderChoice } from './ProviderChoice';
import { JobSummaryLines } from './ProviderMark';
import styles from './AiPage.module.css';

const QUESTION_JOBS: readonly Step[] = ['planner', 'judge', 'reader', 'answer'];
// Anthropic has no embeddings API.
const INDEX_PROVIDERS: readonly LlmProvider[] = ['openai', 'ollama'];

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
  // The list as edited, an emptied id and all, which the order shows until it is filled or removed.
  const listValue = values[def.model];
  const editedModels = Array.isArray(listValue) ? listValue : models;
  const index = job === 'index';
  const step = index ? undefined : (job as Step);
  const defaults = step === undefined ? undefined : catalogue?.providers[provider].defaults[step];
  const recommended =
    index
      ? (catalogue?.providers[provider].embedding_default ?? undefined)
      : defaults === undefined || catalogue === undefined || step === undefined
        ? undefined
        : 'models' in defaults
          ? defaults.models[0]
          : defaultModel(toStrings(values), step, provider, catalogue);
  const options = modelOptions(catalogue, provider, recommended, index);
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

  const chooseIndexModel = (next: string): void => {
    const dimensions = embeddingDimensions(catalogue, next);
    onChangeMany({ EMBEDDING_MODEL: next, ...(dimensions === undefined ? {} : { EMBEDDING_DIMENSIONS: String(dimensions) }) });
  };

  // The judge follows the question job's provider, and the reader the answer job's, until one is
  // chosen for it.
  const leader = job === 'judge' ? 'planner' : job === 'reader' ? 'answer' : undefined;
  const follows =
    leader !== undefined && unsetKeys.has(def.provider) && values[def.provider] === saved[def.provider]
      ? `Follows ${jobDef(leader).label} until you choose one here.`
      : undefined;
  const locked = catalogue === undefined;
  const providerHint = locked ? (catalogueFailed ? CATALOGUE_FAILED : CATALOGUE_LOADING) : follows;
  const third = def.third;
  const thinking = third === undefined ? [] : effortOptions(provider, models);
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
    <div ref={editorRef} id={`job-${job}-editor`}>
      <SettingRow label="Provider" hint={providerHint} requiresReindex={reindexing({ values, saved, reindexKeys }, def.provider)}>
        <ProviderChoice
          label={`${def.label} provider`}
          providers={index ? INDEX_PROVIDERS : PROVIDERS}
          value={provider}
          onChange={chooseProvider}
          disabled={locked}
        />
      </SettingRow>
      {def.list ? (
        <SettingRow
          label="Models"
          wide
          hint="The main model first. If it fails or refuses, the next one is tried."
          requiresReindex={reindexing({ values, saved, reindexKeys }, def.model)}
        >
          <ModelOrder
            label={def.label}
            idBase={`setting-${def.model}`}
            models={editedModels}
            options={options}
            placeholder={PLACEHOLDER[provider]}
            catalogue={catalogue}
            onChange={(next) => onChange(def.model, next)}
          />
        </SettingRow>
      ) : (
        <SettingRow
          label="Model"
          controlId={`setting-${def.model}`}
          requiresReindex={reindexing({ values, saved, reindexKeys }, def.model)}
          hint={index ? 'Changing the provider or model clears the search index and reads every document again.' : undefined}
        >
          <ModelPicker
            id={`setting-${def.model}`}
            label={`${def.label} model`}
            value={String(values[def.model] ?? '')}
            options={options}
            placeholder={index ? 'nomic-embed-text' : PLACEHOLDER[provider]}
            onChange={(next) => (index ? chooseIndexModel(next) : onChange(def.model, next))}
          />
        </SettingRow>
      )}
      {!index && third !== undefined && thinking.length > 0 && (
        <SettingRow label="Thinking" hint="More thinking gives better results, slower and at a higher cost.">
          <span className={styles['thinking']}>
            <SelectField
              id={`setting-${third}`}
              label={`${def.label} thinking`}
              options={thinking}
              value={shownEffort(provider, models, String(values[third] ?? ''))}
              onChange={(next) => onChange(third, next)}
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

/**
 * The editor's well folds shut from the height it has, its inset under it going with it, so its
 * rounded corners stay whole all the way; under reduced motion it goes at once.
 */
function fold(element: HTMLDivElement, signal: AbortSignal): Promise<void> {
  if (prefersReducedMotion()) return Promise.resolve();
  return playExit(element, [
    { height: `${element.offsetHeight}px`, marginBottom: getComputedStyle(element).marginBottom, overflow: 'clip' },
    { height: '0px', marginBottom: '0px', opacity: 0, overflow: 'clip' },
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
  const style = getComputedStyle(element);
  const from =
    folding.length > 0
      ? { height: `${element.offsetHeight}px`, marginBottom: style.marginBottom, opacity: style.opacity }
      : { height: '0px', marginBottom: '0px', opacity: 0 };
  // A fold holds its last frame, so its size is measured only once it is gone.
  for (const animation of folding) animation.cancel();
  element.animate([
      { ...from, overflow: 'clip' },
      { height: `${element.offsetHeight}px`, marginBottom: getComputedStyle(element).marginBottom, opacity: 1, overflow: 'clip' },
    ], {
    duration: readDurationToken('--duration-standard', 240),
    easing: root.getPropertyValue('--easing-out').trim() || 'ease-out',
  });
}

function JobRow(props: JobRowProps): React.ReactElement {
  const { job, open, onToggle, values, saved, catalogue, reindexKeys } = props;
  const def = jobDef(job);
  const keys = [def.provider, def.model, ...(def.third === undefined ? [] : [def.third])];
  const reindexPending = keys.some((key) => reindexing({ values, saved, reindexKeys }, key));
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
      data-keys={keys.join(' ')}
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
          <JobSummaryLines summary={jobSummary(values, job, catalogue)} oneLine />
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
        <h3 className={styles['caption']}>Answering a question</h3>
        {QUESTION_JOBS.map(row)}
      </SettingsGroup>
      <SettingsGroup label="Search index">{row('index')}</SettingsGroup>
    </>
  );
}
