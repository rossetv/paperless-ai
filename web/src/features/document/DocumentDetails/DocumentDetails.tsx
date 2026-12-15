import React from 'react';
import type { DocumentPatch, LibraryDocument, TaxonomyItem } from '../../../api/types';
import { formatLongDate, isoDateOnly } from '../../../lib/formatDate';
import { TaxonomyCombobox } from '../TaxonomyCombobox/TaxonomyCombobox';
import { EditableField } from '../EditableField/EditableField';
import rows from '../detailRow.module.css';

export interface DocumentDetailsProps {
  document: LibraryDocument;
  correspondents: TaxonomyItem[];
  documentTypes: TaxonomyItem[];
  canEdit: boolean;
  /** Each call carries only the field that changed. */
  onPatch: (patch: DocumentPatch) => void;
  onCreateCorrespondent: (name: string) => void;
  onCreateDocumentType: (name: string) => void;
}

/**
 * Resolve a taxonomy id by name; null means nothing selected. Known limitation:
 * a rename in Paperless breaks the lookup until the next index reconcile.
 */
function resolveId(items: TaxonomyItem[], name: string | null): number | null {
  if (name === null) return null;
  return items.find((i) => i.name === name)?.id ?? null;
}

/** The document's facts as label and value rows: sender, type and date can be changed in place. */
export function DocumentDetails({
  document,
  correspondents,
  documentTypes,
  canEdit,
  onPatch,
  onCreateCorrespondent,
  onCreateDocumentType,
}: DocumentDetailsProps): React.ReactElement {
  return (
    <section>
      <h2 className="visually-hidden">Details</h2>
      <dl>
        <TaxonomyCombobox
          label="Sender"
          items={correspondents}
          selectedId={resolveId(correspondents, document.correspondent)}
          selectedName={document.correspondent}
          canEdit={canEdit}
          onSelect={(id) => onPatch({ correspondent_id: id })}
          onCreate={onCreateCorrespondent}
        />
        <TaxonomyCombobox
          label="Type"
          items={documentTypes}
          selectedId={resolveId(documentTypes, document.document_type)}
          selectedName={document.document_type}
          canEdit={canEdit}
          onSelect={(id) => onPatch({ document_type_id: id })}
          onCreate={onCreateDocumentType}
        />
        <EditableField
          label="Dated"
          // The API sends a full timestamp; the date input and the PATCH need the bare YYYY-MM-DD.
          value={isoDateOnly(document.created)}
          displayValue={document.created === null ? '' : formatLongDate(document.created)}
          canEdit={canEdit}
          type="date"
          placeholder="No date"
          onCommit={(next) => onPatch({ document_date: next === '' ? null : next })}
        />
        {document.page_count !== null && (
          <div className={rows['row']}>
            <dt className={rows['label']}>Pages</dt>
            <dd className={rows['value']}>{document.page_count.toLocaleString('en-GB')}</dd>
          </div>
        )}
        <div className={rows['row']}>
          <dt className={rows['label']}>In Paperless</dt>
          <dd className={rows['value']}>#{document.id}</dd>
        </div>
      </dl>
    </section>
  );
}
