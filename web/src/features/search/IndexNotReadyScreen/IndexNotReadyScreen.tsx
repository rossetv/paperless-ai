import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { EmptyState } from '../../../components/patterns/EmptyState/EmptyState';
import { Button } from '../../../components/primitives/Button/Button';
import { getHealthz } from '../../../api/client';
import { useMe } from '../../../api/hooks';
import { useReadiness } from '../../../api/readiness';

export interface IndexNotReadyScreenProps {
  /** Called when the person asks to try again; the page re-runs its request. */
  onRetry: () => void;
  /** `h1` where the page has no heading of its own (a bare document page). */
  messageAs?: 'p' | 'h1';
  /** What waits for the index: a search, the library, or one document. */
  subject?: 'search' | 'library' | 'document';
  /** True while the request is being made again. */
  retrying?: boolean;
  className?: string | undefined;
}

/**
 * Whether the server still lacks the secrets setup saves, so nothing is being read.
 * An admin reads it from the setup checklist; anyone else from the health check, which
 * says `unconfigured` until they are saved.
 */
function useSetupUnfinished(admin: boolean): boolean {
  const readiness = useReadiness({ enabled: admin }).data;
  const health = useQuery({ queryKey: ['healthz'], queryFn: getHealthz, enabled: !admin, retry: false }).data;
  return admin ? (readiness?.missing.length ?? 0) > 0 : health?.status === 'unconfigured';
}

/**
 * Shown when search, the library or a document answers 503: either setup was left before
 * the services were connected, or the index is still being built for the first time.
 */
export function IndexNotReadyScreen({
  onRetry,
  messageAs,
  subject = 'search',
  retrying = false,
  className,
}: IndexNotReadyScreenProps): React.ReactElement {
  const navigate = useNavigate();
  const admin = useMe().data?.user?.role === 'admin';
  const unfinished = useSetupUnfinished(admin);
  const shared = {
    ...(messageAs !== undefined && { messageAs }),
    ...(className !== undefined && { className }),
  };
  const retry = (
    <Button variant="secondary" onClick={onRetry} disabled={retrying} aria-busy={retrying || undefined}>
      {retrying ? 'Trying again…' : 'Retry now'}
    </Button>
  );

  if (unfinished) {
    return (
      <EmptyState
        message="Setup isn't finished."
        {...shared}
        description={
          admin
            ? 'Paperless and the AI provider are not connected yet, so no documents are being read.'
            : 'Paperless and the AI provider are not connected yet. An admin needs to finish setting up Paperless AI.'
        }
        action={admin ? <Button onClick={() => void navigate('/setup')}>Finish setup</Button> : retry}
      />
    );
  }

  const READY = {
    search: 'Search is ready once that finishes',
    library: 'They appear here once that finishes',
    document: 'Documents open once that finishes',
  };
  const ready = READY[subject];
  return (
    <EmptyState
      message="The index is initialising."
      {...shared}
      description={`Your documents are being read and indexed for the first time. ${ready}; a large archive can take a few hours.`}
      action={retry}
    />
  );
}
