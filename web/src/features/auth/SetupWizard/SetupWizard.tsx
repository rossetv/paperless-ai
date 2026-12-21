import React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Brand } from '../../../components/primitives/Brand/Brand';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { queryKeys } from '../../../api/hooks';
import type { MeResponse, SetupStatus, User } from '../../../api/types';
import { cn } from '../../../lib/cn';
import { getReadiness, type Readiness } from '../../../api/readiness';
import { STEPS, firstOpenStep, stepIndex, type StepId } from './steps';
import { TokenStep } from './TokenStep';
import { AccountStep } from './AccountStep';
import { ConnectionsStep, type FailedConnection } from './ConnectionsStep';
import { TagsStep } from './TagsStep';
import { DoneStep } from './DoneStep';
import entry from '../entry.module.css';
import styles from './SetupWizard.module.css';

function StepTrack({
  current,
  skipped,
}: {
  current: number;
  skipped: StepId | null;
}): React.ReactElement {
  return (
    <ol className={styles['track']} aria-label="Setup steps">
      {STEPS.map((step, index) => {
        const state =
          index < current
            ? step.id === skipped
              ? 'skipped'
              : 'done'
            : index === current
              ? 'current'
              : 'next';
        return (
          <li
            key={step.id}
            className={styles['track-step']}
            data-state={state}
            aria-current={state === 'current' ? 'step' : undefined}
          >
            <span className="visually-hidden">
              {step.label}
              {state === 'done' ? ', done' : state === 'skipped' ? ', skipped' : ''}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * First-run setup at `/setup`: setup token, admin account, connections, tags,
 * done. Creating the account signs the admin in, so the later steps use the
 * admin's session. A signed-in admin who comes back starts at the first step
 * the readiness checklist says is still open.
 */
export function SetupWizard(): React.ReactElement {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  // Read once: the gate let us in, and the wizard must not leave when the account it makes flips this.
  const [resuming] = React.useState(
    () => queryClient.getQueryData<SetupStatus>(queryKeys.setupStatus())?.needed === false,
  );
  const [step, setStep] = React.useState<StepId | null>(resuming ? null : 'token');
  const [direction, setDirection] = React.useState<1 | -1>(1);
  const [tagsSkipped, setTagsSkipped] = React.useState(false);
  const [moved, setMoved] = React.useState(false);
  const [token, setToken] = React.useState('');
  const [tokenRejected, setTokenRejected] = React.useState(false);
  const [failedConnections, setFailedConnections] = React.useState<FailedConnection[]>([]);
  const [user, setUser] = React.useState<User | undefined>(
    () => queryClient.getQueryData<MeResponse>(queryKeys.me())?.user,
  );
  const stepRef = React.useRef<HTMLDivElement>(null);

  function go(next: StepId): void {
    setDirection(step === null || stepIndex(next) >= stepIndex(step) ? 1 : -1);
    setStep(next);
    setMoved(true);
  }

  async function loadAndResume(): Promise<void> {
    let readiness: Readiness | undefined;
    try {
      readiness = await getReadiness();
    } catch {
      readiness = undefined;
    }
    go(firstOpenStep(readiness));
  }

  React.useEffect(() => {
    if (resuming) void loadAndResume();
    // Runs once: the steps move on by themselves after this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A screen-reader user hears the new step's title; a sighted one sees no ring on it.
  React.useEffect(() => {
    if (moved) stepRef.current?.querySelector<HTMLElement>('h1')?.focus();
  }, [step, moved]);

  function finish(path = '/'): void {
    queryClient.setQueryData<SetupStatus>(queryKeys.setupStatus(), (old) => ({
      sso: { enabled: false, logoutUrl: null },
      ...old,
      needed: false,
    }));
    if (user !== undefined) queryClient.setQueryData<MeResponse>(queryKeys.me(), { user });
    void queryClient.invalidateQueries({ queryKey: queryKeys.me() });
    navigate(path, { replace: true });
  }

  function body(id: StepId): React.ReactElement {
    switch (id) {
      case 'token':
        return (
          <TokenStep
            initialToken={token}
            rejected={tokenRejected}
            onVerified={(value) => {
              setToken(value);
              setTokenRejected(false);
              go('account');
            }}
          />
        );
      case 'account':
        return (
          <AccountStep
            token={token}
            onCreated={(created) => {
              setUser(created);
              void loadAndResume();
            }}
            onTokenRejected={() => {
              setTokenRejected(true);
              go('token');
            }}
            onAlreadySetUp={() =>
              user === undefined
                ? void queryClient.invalidateQueries({ queryKey: queryKeys.setupStatus() })
                : go('connections')
            }
            onBack={() => go('token')}
          />
        );
      case 'connections':
        return (
          <ConnectionsStep
            onSaved={(failed) => {
              setFailedConnections(failed);
              go('tags');
            }}
            onBack={() => go('account')}
          />
        );
      case 'tags':
        return (
          <TagsStep
            onDone={() => {
              setTagsSkipped(false);
              go('done');
            }}
            onSkip={() => {
              setTagsSkipped(true);
              go('done');
            }}
            onBack={() => go('connections')}
          />
        );
      case 'done':
        return (
          <DoneStep failed={failedConnections} tagsSkipped={tagsSkipped} onFinish={finish} onBack={() => go('tags')} />
        );
    }
  }

  const index = step === null ? 0 : stepIndex(step);
  return (
    <div className={entry['screen']}>
      <div className={entry['top']}>
        <Brand />
      </div>
      <div className={cn(entry['column'], styles['column'])}>
        {step === null ? (
          <LoadingState label="Picking up where you left off" />
        ) : (
          <>
            <StepTrack current={index} skipped={tagsSkipped ? 'tags' : null} />
            <p className={entry['eyebrow']}>
              Step {index + 1} of {STEPS.length} · {STEPS[index]?.label}
            </p>
            <div
              key={step}
              ref={stepRef}
              className={cn(
                styles['step'],
                direction < 0 && styles['back'],
                moved && styles['animate'],
              )}
            >
              {body(step)}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
