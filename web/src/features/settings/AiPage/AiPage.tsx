import React from 'react';
import { useLocation } from 'react-router-dom';
import type { LlmProvider } from '../../../api/types';
import { PageHeader } from '../../../components/primitives/PageHeader/PageHeader';
import { prefersReducedMotion } from '../../../lib/motion';
import { pageById } from '../fieldModel/sections';
import { JOBS } from '../providerSwitch';
import type { Job } from '../providerSwitch';
import type { PageProps } from '../pageProps';
import { Jobs } from './Jobs';
import { Keys, PROVIDER_KEYS } from './Keys';
import { Prices } from './Prices';
import { ProviderSwitch } from './ProviderSwitch';

const PAGE = pageById('ai');

/** What a link to the page asks for: a job's editor, or a provider's key or address. */
type Target = { kind: 'job'; job: Job } | { kind: 'key'; provider: LlmProvider } | null;

function targetOf(hash: string): Target {
  const job = /^#job-(\w+)$/.exec(hash)?.[1];
  if (job !== undefined && JOBS.some((def) => def.job === job)) return { kind: 'job', job: job as Job };
  const provider = /^#key-(\w+)$/.exec(hash)?.[1];
  if (provider === 'openai' || provider === 'anthropic' || provider === 'ollama') return { kind: 'key', provider };
  return null;
}

function bringIntoView(el: HTMLElement | null): void {
  // jsdom has no scrollIntoView.
  if (el === null || typeof el.scrollIntoView !== 'function') return;
  el.scrollIntoView({ block: 'center', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
}

/**
 * The one place to choose any provider, key, model or thinking level: one switch for every job,
 * the keys and addresses the providers need, and what each job runs on. A link to `#job-<job>`
 * opens that job's editor; one to `#key-<provider>` opens that provider's row and focuses its key.
 */
export function AiPage(props: PageProps): React.ReactElement {
  const location = useLocation();
  const [openJobs, setOpenJobs] = React.useState<ReadonlySet<Job>>(() => {
    const target = targetOf(location.hash);
    return new Set(target?.kind === 'job' ? [target.job] : []);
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
    } else {
      openProvider(target.provider, true);
    }
  }, [location.key, location.hash]);

  React.useEffect(() => {
    if (focusKey === null) return;
    const el = document.getElementById(`setting-${focusKey.key}`);
    el?.focus({ preventScroll: true });
    bringIntoView(el);
  }, [focusKey]);

  const choseOllama = (): void => openProvider('ollama', true);

  return (
    <>
      <PageHeader title={PAGE.title} description={PAGE.lede} />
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
