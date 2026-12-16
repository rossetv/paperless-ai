import React from 'react';
import { useLocation } from 'react-router-dom';
import type { LlmProvider } from '../../../api/types';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { pageById } from '../fieldModel/sections';
import { JOBS } from '../providerSwitch';
import type { Job } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { bringIntoView, revealField } from '../revealField';
import { Jobs } from './Jobs';
import { Keys, PROVIDER_KEYS } from './Keys';
import { Prices } from './Prices';
import { ProviderSwitch } from './ProviderSwitch';

const PAGE = pageById('ai');

/** What a link to the page asks for: a job's editor, a provider's key or address, or one field. */
type Target =
  | { kind: 'job'; job: Job }
  | { kind: 'key'; provider: LlmProvider }
  | { kind: 'field'; key: string; job: Job | undefined }
  | null;

function targetOf(hash: string): Target {
  const job = /^#job-(\w+)$/.exec(hash)?.[1];
  if (job !== undefined && JOBS.some((def) => def.job === job)) return { kind: 'job', job: job as Job };
  const provider = /^#key-(\w+)$/.exec(hash)?.[1];
  if (provider === 'openai' || provider === 'anthropic' || provider === 'ollama') return { kind: 'key', provider };
  const key = /^#setting-(\w+)$/.exec(hash)?.[1];
  if (key !== undefined) {
    return { kind: 'field', key, job: JOBS.find((def) => [def.provider, def.model, def.third].includes(key))?.job };
  }
  return null;
}

/**
 * The one place to choose any provider, key, model or thinking level: one switch for every job,
 * the keys and addresses the providers need, and what each job runs on. A link to `#job-<job>`
 * opens that job's editor; one to `#key-<provider>` opens that provider's row and focuses its key;
 * one to `#setting-<key>` opens the job editor the field is in and focuses it.
 */
export function AiPage(props: PageProps): React.ReactElement {
  const location = useLocation();
  const [openJobs, setOpenJobs] = React.useState<ReadonlySet<Job>>(() => {
    const target = targetOf(location.hash);
    const job = target?.kind === 'job' || target?.kind === 'field' ? target.job : undefined;
    return new Set(job === undefined ? [] : [job]);
  });
  const [openKeys, setOpenKeys] = React.useState<ReadonlySet<LlmProvider>>(new Set());
  // A key to focus once its row has rendered.
  const [focusKey, setFocusKey] = React.useState<{ key: string } | null>(null);

  const openProvider = (provider: LlmProvider, focus: boolean): void => {
    setOpenKeys((open) => new Set([...open, provider]));
    if (focus) setFocusKey({ key: PROVIDER_KEYS[provider][0] ?? '' });
  };

  // Each arrival, even at the same address, is a new request to show its target.
  React.useEffect(() => {
    const target = targetOf(location.hash);
    if (target === null) return;
    if (target.kind === 'job') {
      setOpenJobs((open) => new Set([...open, target.job]));
      requestAnimationFrame(() => bringIntoView(document.getElementById(`job-${target.job}`)));
    } else if (target.kind === 'field') {
      const { job } = target;
      if (job !== undefined) setOpenJobs((open) => new Set([...open, job]));
      setFocusKey({ key: target.key });
    } else {
      openProvider(target.provider, true);
    }
  }, [location.key, location.hash]);

  React.useEffect(() => {
    if (focusKey === null) return;
    // In a job's list of models, a box with no id in it is what a link to the setting is about.
    // A row opened again since shows its empty id as an unchosen pick, so the lists count too.
    const key = focusKey.key;
    const fields = `input[id^="setting-${key}-"], select[id^="setting-${key}-"], input#setting-${key}, select#setting-${key}`;
    // A new backup not yet begun is not one of them.
    const empty = Array.from(document.querySelectorAll<HTMLInputElement | HTMLSelectElement>(fields)).find(
      (field) => field.value.trim() === '' && !field.id.startsWith(`setting-${key}-new`),
    );
    revealField(empty ?? document.getElementById(`setting-${focusKey.key}`));
  }, [focusKey]);

  const choseOllama = (): void => openProvider('ollama', true);

  return (
    <>
      <PageHeader title={PAGE.title} description={PAGE.lede} />
      {props.alert}
      <ProviderSwitch {...props} onChoseOllama={choseOllama} />
      <Keys {...props} opened={openKeys} onOpen={(provider) => openProvider(provider, true)} />
      <Jobs
        {...props}
        openJobs={openJobs}
        onToggle={(job) =>
          setOpenJobs((open) => {
            const next = new Set(open);
            if (next.has(job)) next.delete(job);
            else next.add(job);
            return next;
          })
        }
        onChoseOllama={choseOllama}
      />
      <Prices values={props.values} catalogue={props.catalogue} />
    </>
  );
}
