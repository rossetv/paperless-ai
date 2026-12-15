import React from 'react';
import { useTags } from '../../../api/hooks/taxonomy';
import { NumberField } from './NumberField';
import { SelectField } from './SelectField';

export interface TagFieldProps {
  id: string;
  label: string;
  /** The tag's ID in Paperless; 0 for none. */
  value: number;
  onChange: (value: number) => void;
}

/**
 * A Paperless tag, picked by its name from Paperless's own list, with None for no tag. The ID is
 * typed by hand only when the list cannot be loaded.
 */
export function TagField({ id, label, value, onChange }: TagFieldProps): React.ReactElement {
  const tags = useTags();
  if (tags.isError) {
    return <NumberField label={label} value={value} min={0} onChange={onChange} />;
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
