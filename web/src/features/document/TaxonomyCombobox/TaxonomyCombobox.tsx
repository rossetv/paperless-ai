/**
 * A detail row whose value is picked from a list, with a create-new option, for
 * the sender and document type. Read-only, it shows the name as plain text.
 * Renders a `dt`/`dd` pair, so it belongs in a `<dl>`.
 */
import React, { useId } from 'react';
import type { TaxonomyItem } from '../../../api/types';
import { FilterableListbox } from '../../../components/patterns/FilterableListbox/FilterableListbox';
import type { FilterableItem } from '../../../components/patterns/FilterableListbox/FilterableListbox';
import rows from '../detailRow.module.css';

export interface TaxonomyComboboxProps {
  label: string;
  items: TaxonomyItem[];
  selectedId: number | null;
  /** The name to show, when known before the list has loaded; defaults to the selected item's. */
  selectedName?: string | null;
  canEdit: boolean;
  /** Called with `null` when the user picks "Clear". */
  onSelect: (id: number | null) => void;
  /** Called with the trimmed query when the user picks "Create <query>". */
  onCreate: (name: string) => void;
}

export function TaxonomyCombobox({
  label, items, selectedId, selectedName, canEdit, onSelect, onCreate,
}: TaxonomyComboboxProps): React.ReactElement {
  const uid = useId();
  const shownName = selectedName !== undefined ? selectedName : (items.find((i) => i.id === selectedId)?.name ?? null);

  const listboxItems: FilterableItem<number>[] = items.map((i) => ({
    value: i.id,
    label: i.name,
    meta: `${i.document_count} ${i.document_count === 1 ? 'doc' : 'docs'}`,
  }));

  return (
    <div className={rows['row']}>
      <dt className={rows['label']}>{label}</dt>
      <dd className={rows['value']}>
        {canEdit ? (
          <FilterableListbox<number>
            id={`taxonomy-combobox-${uid}`}
            className={rows['picker']}
            items={listboxItems}
            value={selectedId}
            onSelect={(id) => onSelect(id)}
            onCreate={onCreate}
            placeholder={`Find or add a ${label.toLowerCase()}`}
            triggerLabel="—"
            selectedLabel={shownName ?? undefined}
            clearOption={selectedId !== null ? { label: 'Clear', onClear: () => onSelect(null) } : undefined}
          />
        ) : (
          (shownName ?? <span className={rows['empty']}>—</span>)
        )}
      </dd>
    </div>
  );
}
