import React from 'react';
import { useTags } from '../../../api/hooks/taxonomy';
import { NumberField } from './NumberField';
import { SelectField } from './SelectField';

/** The largest ID Paperless's database holds. */
const MAX_ID = 2_147_483_647;

export interface TagFieldProps {
  id: string;
  label: string;
  /** The tag's ID in Paperless; 0 for none. */
  value: number;
  onChange: (value: number) => void;
  /** A tag ID typed out of range, while the ID is typed by hand. */
  rejected: string | undefined;
  onReject: (text: string | null) => void;
}

/**
 * A Paperless tag, picked by its name from Paperless's own list, with None for no tag. The ID is
 * typed by hand only when the list cannot be loaded.
 */
export function TagField({ id, label, value, onChange, rejected, onReject }: TagFieldProps): React.ReactElement {
  const tags = useTags();
  const typed = tags.isError;
  // A number refused while the list was down would block Save from a box no longer shown.
  React.useEffect(() => {
    if (!typed && rejected !== undefined) onReject(null);
  }, [typed, rejected, onReject]);
  if (typed) {
    return <NumberField id={id} label={label} value={value} min={0} max={MAX_ID} onChange={onChange} rejected={rejected} onReject={onReject} />;
  }
  const known = tags.data ?? [];
  const listed = known.some((tag) => tag.id === value);
  const options = [
    { value: '0', label: 'None' },
    ...(value !== 0 && !listed
      ? [{ value: String(value), label: tags.data === undefined ? `Tag ${value}` : `Tag ${value}, not in Paperless` }]
      : []),
    ...[...known].sort((a, b) => a.name.localeCompare(b.name)).map((tag) => ({ value: String(tag.id), label: tag.name })),
  ];
  return (
    <SelectField id={id} label={label} value={String(value)} options={options} onChange={(next) => onChange(Number(next))} />
  );
}
