import React from 'react';
import { useLocation, useParams, useSearchParams } from 'react-router-dom';
import { useDocument, useMe } from '../../../api/hooks';
import { ApiError } from '../../../api/client';
import { Paper } from '../../../components/primitives/Paper/Paper';
import { LoadingState } from '../../../components/patterns/LoadingState/LoadingState';
import { IndexNotReadyScreen } from '../../search/IndexNotReadyScreen/IndexNotReadyScreen';
import { DocumentScreen, type Role } from '../DocumentScreen/DocumentScreen';
import { DocumentErrorScreen } from '../DocumentErrorScreen/DocumentErrorScreen';
import { DocumentFrame } from '../DocumentFrame/DocumentFrame';
import { DocumentBar, type DocumentParent } from '../DocumentBar/DocumentBar';
import { readCite, readCitedPassages } from '../citation';

export interface DocumentRouteProps {
  /** Where the document was opened from, worked out by each route from its own URL. */
  parentOf: (params: URLSearchParams) => DocumentParent;
}

function roleOf(role: string | undefined): Role {
  return role === 'admin' ? 'admin' : role === 'member' ? 'member' : 'readonly';
}

/**
 * One document by the id in the URL, in every state: loading, missing, the
 * index not ready, failed, and loaded. Every state keeps the document's bar,
 * since on a phone it is the only way back.
 */
export function DocumentRoute({ parentOf }: DocumentRouteProps): React.ReactElement {
  const { id } = useParams<{ id: string }>();
  const parsed = id !== undefined && /^\d+$/.test(id) ? Number(id) : NaN;
  const documentId = parsed > 0 ? parsed : null;
  const [searchParams] = useSearchParams();
  const { state } = useLocation();
  const parent = parentOf(searchParams);

  const docQuery = useDocument(documentId);
  // An unresolved `me` counts as read-only, so the page shows at once and the
  // editing controls appear once it resolves.
  const role = roleOf(useMe().data?.user?.role);
  const passages = React.useMemo(() => readCitedPassages(state), [state]);

  const backOnly = <DocumentBar parent={parent} />;

  // A retry clears the query's error while it runs; the failure stays on screen, busy, until it answers.
  const status = docQuery.error instanceof ApiError ? docQuery.error.status : null;
  const lastFailure = React.useRef<{ status: number | null } | null>(null);
  if (docQuery.error !== null) lastFailure.current = { status };
  else if (docQuery.data !== undefined) lastFailure.current = null;
  const retrying = docQuery.isFetching && lastFailure.current !== null;
  const shownStatus = retrying ? (lastFailure.current?.status ?? null) : status;

  if (docQuery.isLoading && !retrying) {
    return (
      <DocumentFrame
        paper={<Paper as="div">{null}</Paper>}
        side={<LoadingState label="Loading the document" />}
        bar={backOnly}
      />
    );
  }

  // A cached copy survives a failed refetch, but not a 404: the document is gone.
  // An id that is no document's (not a number, or refused by the server) is not found either.
  const notFound = documentId === null || shownStatus === 404 || shownStatus === 422;
  const retry = (): void => void docQuery.refetch();

  if (docQuery.data === undefined || notFound) {
    if (shownStatus === 503) {
      return (
        <DocumentFrame
          paper={<IndexNotReadyScreen messageAs="h1" subject="document" onRetry={retry} retrying={retrying} />}
          bar={backOnly}
        />
      );
    }
    return (
      <DocumentFrame
        paper={notFound ? <DocumentErrorScreen notFound /> : <DocumentErrorScreen notFound={false} onRetry={retry} retrying={retrying} />}
        bar={backOnly}
      />
    );
  }

  return (
    <DocumentScreen
      key={docQuery.data.id}
      document={docQuery.data}
      parent={parent}
      role={role}
      passages={passages}
      cite={readCite(searchParams)}
    />
  );
}
