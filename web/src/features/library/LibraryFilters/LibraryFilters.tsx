import React, { useEffect, useState } from 'react';
import { Button } from '../../../components/primitives/Button/Button';
import { Chip } from '../../../components/primitives/Chip/Chip';
import { Input } from '../../../components/primitives/Input/Input';
import { Modal } from '../../../components/patterns/Modal/Modal';
import { Select } from '../../../components/patterns/Select/Select';
import type { FacetsResponse, TaxonomyEntry } from '../../../api/types';
import { offered, withCount } from './facets';
import styles from './LibraryFilters.module.css';

export interface ExtraFilters {
  correspondent_id: number | null;
  tag_ids: number[];
  date_from: string | null;
  date_to: string | null;
}

export interface LibraryFiltersProps {
  isOpen: boolean;
  onClose: () => void;
  /** Undefined while the facets load or when they could not be loaded. */
  facets: FacetsResponse | undefined;
  filters: ExtraFilters;
  onApply: (filters: ExtraFilters) => void;
}

export const REVERSED_DATES_MESSAGE = 'The start date is after the end date.';

/** True when both dates are set and the range runs backwards; ISO dates compare as text. */
export function datesReversed(from: string | null, to: string | null): boolean {
  return from !== null && from !== '' && to !== null && to !== '' && from > to;
}

const NO_FILTERS: ExtraFilters = { correspondent_id: null, tag_ids: [], date_from: null, date_to: null };

/** The filters beyond kind: sender, tags and a date range. Counts show how many documents each matches. */
export function LibraryFilters({ isOpen, onClose, facets, filters, onApply }: LibraryFiltersProps): React.ReactElement {
  const [draft, setDraft] = useState(filters);

  // Each opening starts from what is applied, so a dismissed edit does not linger.
  useEffect(() => {
    if (isOpen) setDraft(filters);
    // Only the opening matters: the filters change when this dialog applies them.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen]);

  const reversed = datesReversed(draft.date_from, draft.date_to);
  const senders: TaxonomyEntry[] = facets === undefined ? [] : offered(facets.correspondents, draft.correspondent_id === null ? [] : [draft.correspondent_id]);
  const tags: TaxonomyEntry[] = facets === undefined ? [] : offered(facets.tags, draft.tag_ids);

  function toggleTag(id: number): void {
    setDraft((d) => ({ ...d, tag_ids: d.tag_ids.includes(id) ? d.tag_ids.filter((t) => t !== id) : [...d.tag_ids, id] }));
  }

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Filters"
      footer={
        <>
          <Button variant="ghost" onClick={() => setDraft(NO_FILTERS)}>
            Clear
          </Button>
          <Button
            disabled={reversed}
            onClick={() => {
              onApply(draft);
              onClose();
            }}
          >
            Apply
          </Button>
        </>
      }
    >
      <div className={styles['form']}>
        {facets === undefined ? (
          <p className={styles['note']}>The senders and tags could not be loaded. Dates still work.</p>
        ) : (
          <>
            <Select
              id="library-sender"
              label="Sender"
              placeholder="Any sender"
              value={draft.correspondent_id === null ? '' : String(draft.correspondent_id)}
              options={[
                { value: '', label: 'Any sender' },
                ...senders.map((s) => ({ value: String(s.id), label: withCount(s) })),
              ]}
              onChange={(value) => setDraft((d) => ({ ...d, correspondent_id: value === '' ? null : Number(value) }))}
            />
            {tags.length > 0 && (
              <div role="group" aria-labelledby="library-tags-label" className={styles['tags']}>
                <span id="library-tags-label" className={styles['label']}>
                  Tags
                </span>
                <div className={styles['tag-list']}>
                  {tags.map((tag) => (
                    <Chip
                      key={tag.id}
                      selected={draft.tag_ids.includes(tag.id)}
                      onClick={() => toggleTag(tag.id)}
                      {...(tag.count === undefined ? {} : { count: tag.count })}
                    >
                      {tag.name}
                    </Chip>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
        <div className={styles['dates']}>
          <Input
            id="library-from"
            type="date"
            label="From"
            value={draft.date_from ?? ''}
            error={reversed ? REVERSED_DATES_MESSAGE : undefined}
            onChange={(event) => setDraft((d) => ({ ...d, date_from: event.target.value === '' ? null : event.target.value }))}
          />
          <Input
            id="library-to"
            type="date"
            label="To"
            value={draft.date_to ?? ''}
            onChange={(event) => setDraft((d) => ({ ...d, date_to: event.target.value === '' ? null : event.target.value }))}
          />
        </div>
      </div>
    </Modal>
  );
}
