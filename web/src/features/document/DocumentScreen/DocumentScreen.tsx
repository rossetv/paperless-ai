/**
 * The document view: the page on the left, what is known about it beside it
 * (or below, on narrower screens), and the document's bar at the foot.
 */
import React from 'react';
import { useNavigate } from 'react-router-dom';
import type { LibraryDocument } from '../../../api/types';
import { useReclassifyDocument, useRetranscribeDocument, useDeleteDocument } from '../../../api/hooks';
import { errorDetail } from '../../../api/client';
import { Chip } from '../../../components/primitives/Chip/Chip';
import { Button } from '../../../components/primitives/Button/Button';
import { Toast, type ToastVariant } from '../../../components/patterns/Toast/Toast';
import { DocumentTitle } from '../DocumentTitle/DocumentTitle';
import { DocumentView } from '../DocumentView/DocumentView';
import { DocumentDetails } from '../DocumentDetails/DocumentDetails';
import { CitedPassages } from '../CitedPassages/CitedPassages';
import { TagEditor } from '../TagEditor/TagEditor';
import { SaveStatusPill } from '../SaveStatusPill/SaveStatusPill';
import { DeleteConfirmModal } from '../DeleteConfirmModal/DeleteConfirmModal';
import { DocumentBar, backHref, type DocumentAction, type DocumentParent } from '../DocumentBar/DocumentBar';
import { DocumentFrame, useDetailsBeside } from '../DocumentFrame/DocumentFrame';
import { useDocumentEdits } from '../useDocumentEdits';
import type { CitedPassage } from '../../../api/ask';
import styles from './DocumentScreen.module.css';

/** Access level of the current user: admins edit and delete, members edit, read-only users view. */
export type Role = 'admin' | 'member' | 'readonly';

export interface DocumentScreenProps {
  document: LibraryDocument;
  parent: DocumentParent;
  role: Role;
  /** What the answer quoted from this document, when opened from a citation. */
  passages?: CitedPassage[];
  /** The citation's number in the answer. */
  cite?: number | null;
}

export function DocumentScreen({
  document,
  parent,
  role,
  passages = [],
  cite = null,
}: DocumentScreenProps): React.ReactElement {
  const navigate = useNavigate();
  const reclassify = useReclassifyDocument();
  const retranscribe = useRetranscribeDocument();
  const deleteDoc = useDeleteDocument();
  const canEdit = role !== 'readonly';

  // Each toast gets its own key, so a new one starts its own timer and role.
  const [toast, setToast] = React.useState<{ id: number; message: string; variant: ToastVariant } | null>(null);
  const showToast = (message: string, variant: ToastVariant): void =>
    setToast((prev) => ({ id: (prev?.id ?? 0) + 1, message, variant }));
  const notify = {
    info: (message: string) => showToast(message, 'info'),
    error: (message: string) => showToast(message, 'error'),
  };
  const notifyError = (fallback: string) => (err: Error): void => notify.error(errorDetail(err, fallback));

  const edits = useDocumentEdits(document, canEdit, notify);
  const { shown } = edits;
  const title = shown.title ?? `Document ${document.id}`;

  // Opened from a citation, the reading view scrolls to its marks; the quotes
  // beside it are scrolled to only when nothing could be marked.
  const reading = cite !== null && passages.length > 0;
  const [unmarked, setUnmarked] = React.useState(false);
  const onUnmarked = React.useCallback(() => setUnmarked(true), []);
  // Where the details fall below the A4 sheet, the quote goes above it so it is on the first screen.
  const beside = useDetailsBeside();
  const cited = <CitedPassages passages={passages} cite={cite} autoScroll={!reading || unmarked} />;

  const [confirmingDelete, setConfirmingDelete] = React.useState(false);
  const [deleteError, setDeleteError] = React.useState<string | null>(null);

  const actions =
    role === 'readonly'
      ? []
      : [
          { id: 'reclassify' as const, label: 'Re-classify with AI', disabled: reclassify.isPending },
          { id: 'retranscribe' as const, label: 'Re-transcribe with AI', disabled: retranscribe.isPending },
          ...(role === 'admin' ? [{ id: 'delete' as const, label: 'Delete document', disabled: deleteDoc.isPending }] : []),
        ];

  function onAction(action: DocumentAction): void {
    if (action === 'reclassify') {
      reclassify.mutate(document.id, {
        onSuccess: () => notify.info('Queued for re-classification.'),
        onError: notifyError("Couldn't queue re-classification."),
      });
    } else if (action === 'retranscribe') {
      retranscribe.mutate(document.id, {
        onSuccess: () => notify.info('Queued for re-transcription.'),
        onError: notifyError("Couldn't queue re-transcription."),
      });
    } else {
      setConfirmingDelete(true);
    }
  }

  return (
    <>
      <DocumentFrame
        paper={
          <div className={styles['paper']}>
            {!beside && cited}
            <DocumentView
              documentId={document.id}
              title={title}
              passages={passages}
              cited={cite !== null}
              onUnmarked={onUnmarked}
            />
          </div>
        }
        side={
          <>
            <header className={styles['head']}>
              <DocumentTitle
                title={shown.title}
                canEdit={canEdit}
                onChange={(next) => edits.editFields({ title: next === '' ? null : next })}
              />
              <div className={styles['byline']}>
                {shown.correspondent !== null && <p className={styles['sender']}>{shown.correspondent}</p>}
                <SaveStatusPill
                  status={edits.saveStatus}
                  {...(edits.saveStatus === 'error' ? { onRetry: edits.retry } : {})}
                />
              </div>
            </header>

            {beside && cited}

            <DocumentDetails
              document={shown}
              correspondents={edits.correspondents}
              documentTypes={edits.documentTypes}
              canEdit={canEdit}
              onPatch={edits.editFields}
              onCreateCorrespondent={edits.createCorrespondent}
              onCreateDocumentType={edits.createDocumentType}
            />

            <section>
              <h2 className="visually-hidden">Tags</h2>
              {edits.tags === undefined && shown.tags.length > 0 && (
                <div className={styles['tags-known']}>
                  {shown.tags.map((name) => (
                    <Chip key={name}>{name}</Chip>
                  ))}
                </div>
              )}
              {edits.tagsFailed ? (
                <div className={styles['tags-failed']}>
                  <p>Couldn't load tags</p>
                  <Button variant="secondary" size="small" onClick={edits.reloadTags} disabled={edits.tagsReloading}>
                    Load tags again
                  </Button>
                </div>
              ) : (
                edits.tags !== undefined || shown.tags.length === 0 ? (
                  <TagEditor
                    selectedIds={edits.shownTagIds}
                    availableTags={edits.tags ?? []}
                    canEdit={canEdit && edits.tags !== undefined}
                    onAdd={edits.addTag}
                    onRemove={edits.removeTag}
                    onCreate={edits.createTag}
                  />
                ) : null
              )}
            </section>
          </>
        }
        bar={<DocumentBar parent={parent} document={shown} actions={actions} onAction={onAction} />}
      />

      {confirmingDelete && (
        <DeleteConfirmModal
          title={title}
          pending={deleteDoc.isPending}
          error={deleteError}
          onCancel={() => {
            if (deleteDoc.isPending) return;
            setConfirmingDelete(false);
            setDeleteError(null);
          }}
          onConfirm={() => {
            if (deleteDoc.isPending) return;
            setDeleteError(null);
            deleteDoc.mutateAsync(document.id).then(
              () => navigate(backHref(parent)),
              (err: unknown) => setDeleteError(errorDetail(err, "Couldn't delete the document.")),
            );
          }}
        />
      )}

      {toast !== null && (
        <Toast
          key={toast.id}
          message={toast.message}
          variant={toast.variant}
          onDismiss={() => setToast(null)}
          // Errors stay until dismissed so they can be read at any pace.
          {...(toast.variant === 'info' ? { dismissAfterMs: 6_000 } : {})}
        />
      )}
    </>
  );
}
