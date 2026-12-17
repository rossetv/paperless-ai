/**
 * The control for one settings field.
 */

import React from 'react';
import { TextField } from '../controls/TextField';
import { ListField } from '../controls/ListField';
import { TagField } from '../controls/TagField';
import { SelectField } from '../controls/SelectField';
import { NumberField } from '../controls/NumberField';
import { DurationField } from '../controls/DurationField';
import { Toggle } from '../../../components/primitives/Toggle/Toggle';
import { Segmented } from '../../../components/primitives/Segmented/Segmented';
import { SecretField } from '../SecretField/SecretField';
import controls from '../controls/controls.module.css';
import type { ConfigValue, SettingsField } from '../fieldModel';

export interface FieldControlProps {
  field: SettingsField;
  value: ConfigValue | undefined;
  onChange: (key: string, value: ConfigValue | null) => void;
  /** Numbers typed out of range, by key, and where a number box reports one. */
  rejected: Readonly<Record<string, string>>;
  onReject: (key: string, text: string | null) => void;
  /**
   * The id for the underlying input, for label association. Omit for controls that are not a
   * single labellable element (Segmented, SecretField).
   */
  controlId?: string;
}

/** Renders the primitive matching `field.control.kind`. */
export function FieldControl({
  field,
  value,
  onChange,
  rejected,
  onReject,
  controlId,
}: FieldControlProps): React.ReactElement {
  const control = field.control;

  switch (control.kind) {
    case 'number':
      return (
        <NumberField
          id={controlId}
          label={field.label}
          value={typeof value === 'number' ? value : 0}
          min={control.min}
          max={control.max}
          {...(control.step !== undefined ? { step: control.step } : {})}
          suffix={control.suffix}
          onChange={(next) => onChange(field.key, next)}
          rejected={rejected[field.key]}
          onReject={(text) => onReject(field.key, text)}
        />
      );

    case 'duration':
      return (
        <DurationField
          id={controlId}
          label={field.label}
          value={typeof value === 'number' ? value : 0}
          min={control.min}
          max={control.max}
          units={control.units}
          onChange={(next) => onChange(field.key, next)}
          rejected={rejected[field.key]}
          onReject={(text) => onReject(field.key, text)}
        />
      );

    case 'toggle':
      return (
        <Toggle
          label={field.label}
          checked={value === true}
          onChange={(next) => onChange(field.key, next)}
        />
      );

    case 'segmented': {
      // The environment may spell an option in another case; select it without rewriting the value.
      const current = typeof value === 'string' ? value : '';
      const match = control.options.find((o) => o.value.toLowerCase() === current.toLowerCase());
      return (
        <Segmented
          label={field.label}
          options={control.options}
          value={match?.value ?? current}
          className={controls['segmented'] ?? ''}
          onChange={(next) => onChange(field.key, next)}
        />
      );
    }

    case 'select':
      return (
        <SelectField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          value={String(typeof value === 'number' ? value : control.fallback)}
          options={control.options.map((o) => ({ value: String(o.value), label: o.label }))}
          onChange={(next) => onChange(field.key, Number(next))}
        />
      );

    case 'tag':
      return (
        <TagField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          value={typeof value === 'number' ? value : 0}
          onChange={(next) => onChange(field.key, next)}
          rejected={rejected[field.key]}
          onReject={(text) => onReject(field.key, text)}
        />
      );

    case 'secret':
      return (
        <SecretField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          maskedValue={typeof value === 'string' ? value : ''}
          onChange={(next) => onChange(field.key, next)}
        />
      );

    case 'list':
      return (
        <ListField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          value={Array.isArray(value) ? value : []}
          onChange={(next) => onChange(field.key, next)}
        />
      );

    case 'text':
    default: {
      const textMono = control.kind === 'text' ? (control.mono ?? false) : false;
      const textPlaceholder = control.kind === 'text' ? control.placeholder : undefined;
      return (
        <TextField
          id={controlId ?? `setting-${field.key}`}
          label={field.label}
          mono={textMono}
          placeholder={textPlaceholder}
          value={typeof value === 'string' ? value : ''}
          onChange={(next) => onChange(field.key, next)}
        />
      );
    }
  }
}
